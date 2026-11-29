"""Pruefstand: alle Engines ueber die Testsets laufen lassen und vergleichen.

    uv run python run.py                                  # Standard-Engines, alle Sets
    uv run python run.py --engines whisper-turbo-glossar,parakeet-v3 --sets smoke,robust
    uv run python run.py --list                           # Engines und Sets anzeigen

Jede Engine laeuft in einem eigenen Prozess (worker.py). Ergebnis:
results/<zeitstempel>.json und eine Markdown-Tabelle auf stdout.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engines import ENGINES, REPO_ROOT, glossary_terms  # noqa: E402
from metrics import flags, normalize, term_hits, word_errors  # noqa: E402

BENCH_DIR = Path(__file__).resolve().parent
TESTSET = BENCH_DIR / "testset"
RESULTS = BENCH_DIR / "results"
SET_ORDER = ["smoke", "vorlesen", "alltag", "robust"]


# ─── Eingaben ───

def available_sets():
    sets = [p.name for p in TESTSET.iterdir() if p.is_dir() and any(p.glob("*.wav"))] if TESTSET.exists() else []
    return sorted(sets, key=lambda s: (SET_ORDER.index(s) if s in SET_ORDER else 99, s))


def collect_files(sets):
    files = []
    for name in sets:
        folder = TESTSET / name
        if not folder.is_dir():
            print(f"Warnung: Set {name!r} gibt es nicht ({folder})", file=sys.stderr)
            continue
        for wav in sorted(folder.glob("*.wav")):
            ref = wav.with_suffix(".txt")
            if not ref.exists():
                print(f"Warnung: {wav.name} ohne Referenz {ref.name} — uebersprungen", file=sys.stderr)
                continue
            files.append({
                "set": name,
                "id": wav.stem,
                "wav": str(wav),
                "reference": ref.read_text(encoding="utf-8").strip(),
            })
    return files


def resolve_engines(spec):
    if spec in ("default", "all"):
        return [k for k, cls in ENGINES.items() if spec == "all" or cls.default]
    keys = [k.strip() for k in spec.split(",") if k.strip()]
    unknown = [k for k in keys if k not in ENGINES]
    if unknown:
        sys.exit(f"Unbekannte Engine(s): {', '.join(unknown)} — siehe --list")
    return keys


def model_disk_gb(hf_id):
    """Groesse des Modells im HF-Cache (nur heruntergeladene Dateien).

    Direkt im Cache-Ordner nachgesehen: snapshot_download(local_files_only=True)
    lehnt Teil-Downloads ab (z. B. Nemotron ohne evaluation/).
    """
    try:
        from huggingface_hub.constants import HF_HUB_CACHE

        repo = Path(HF_HUB_CACHE) / ("models--" + hf_id.replace("/", "--"))
        ref = repo / "refs" / "main"
        if ref.exists():
            path = repo / "snapshots" / ref.read_text().strip()
        else:
            path = max((repo / "snapshots").iterdir(), key=lambda p: p.stat().st_mtime)
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    except Exception:
        return None
    return total / 1e9


def unload_app_models():
    """Bittet den App-Server, Whisper und das LLM freizugeben. App und Server laufen weiter."""
    cmd = [
        "uv", "run", "--no-sync", "python", "-c",
        "from voice_transcript.asr import unload_models; print(unload_models())",
    ]
    # --no-sync: die App-.venv nur benutzen, nie veraendern. VIRTUAL_ENV zeigt sonst
    # auf die Pruefstand-.venv und irritiert uv.
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    try:
        r = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=90)
        return (r.stdout or r.stderr).strip()
    except Exception as e:
        return f"{type(e).__name__}: {e}"


# ─── Auswertung ───

def evaluate(raw, files_by_key, terms):
    """Kennzahlen pro Datei und pro Set fuer das Ergebnis eines Workers."""
    per_set = {}
    for entry in raw.get("files", []):
        ref = files_by_key[(entry["set"], entry["id"])]["reference"]
        hyp = entry.get("text") or ""
        ref_n, hyp_n = normalize(ref), normalize(hyp)
        errors, n_words, detail = word_errors(ref_n, hyp_n)
        expected, found = term_hits(terms, ref, hyp)
        entry.update({
            "reference": ref,
            "wer": errors / n_words if n_words else None,
            "word_errors": errors,
            "ref_words": n_words,
            "error_detail": detail,
            "terms_expected": expected,
            "terms_found": found,
            "terms_missed": [t for t in expected if t not in found],
            "flags": flags(hyp, ref) if "error" not in entry else {"error": entry["error"]},
        })
        if entry.get("seconds") and entry.get("audio_s"):
            entry["rtf"] = entry["seconds"] / entry["audio_s"]
        per_set.setdefault(entry["set"], []).append(entry)

    summary = {}
    for name, entries in per_set.items():
        ok = [e for e in entries if "error" not in e]
        words = sum(e["ref_words"] for e in ok)
        errors = sum(e["word_errors"] for e in ok)
        expected = sum(len(e["terms_expected"]) for e in ok)
        found = sum(len(e["terms_found"]) for e in ok)
        seconds = sum(e.get("seconds") or 0 for e in ok)
        audio = sum(e.get("audio_s") or 0 for e in ok)
        s = {
            "files": len(entries),
            "failed": len(entries) - len(ok),
            "wer": errors / words if words else None,
            "word_errors": errors,
            "ref_words": words,
            "terms_found": found,
            "terms_expected": expected,
            "term_hit_rate": found / expected if expected else None,
            "seconds": seconds,
            "audio_s": audio,
            "rtf": seconds / audio if audio else None,
            "repetition_loops": sum(1 for e in entries if "repetition_loop" in e["flags"]),
            "bad_chars": sum(1 for e in entries if "bad_chars" in e["flags"]),
            "hallucinations": sum(1 for e in entries if e["flags"].get("hallucination")),
            "empty_refs": sum(1 for e in entries if not e["ref_words"]),
        }
        streamed = [e for e in ok if e.get("first_text_s") is not None or e.get("final_latency_s") is not None]
        if streamed:
            ttft = [e["first_text_s"] for e in streamed if e.get("first_text_s") is not None and e["ref_words"]]
            lat = [e["final_latency_s"] for e in streamed if e.get("final_latency_s") is not None]
            busy = sum(e.get("busy_s") or 0 for e in streamed)
            s["first_text_s_mean"] = sum(ttft) / len(ttft) if ttft else None
            s["final_latency_s_mean"] = sum(lat) / len(lat) if lat else None
            s["final_latency_s_max"] = max(lat) if lat else None
            s["busy_rtf"] = busy / audio if audio else None
        summary[name] = s
    return summary


# ─── Ausgabe ───

def _pct(x):
    return "–" if x is None else f"{100 * x:.1f} %"


def _num(x, fmt="{:.2f}"):
    return "–" if x is None else fmt.format(x)


def markdown(result):
    lines = [
        "| Engine | Set | Dateien | WER | Fachbegriffe | Laden s | RTF | Peak GB | Loops | Zeichen | Halluz. | TTFT s | Latenz s |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, eng in result["engines"].items():
        if eng.get("error") and not eng.get("summary"):
            lines.append(f"| {key} | – | – | Fehler: {eng['error'][:60]} | | | | | | | | | |")
            continue
        for name, s in eng["summary"].items():
            terms = f"{s['terms_found']}/{s['terms_expected']}" if s["terms_expected"] else "–"
            halluz = f"{s['hallucinations']}/{s['empty_refs']}" if s["empty_refs"] else "–"
            # Streaming laeuft im Takt der Uhr (Wanduhr-RTF ~1); aussagekraeftig ist die Rechenlast.
            rtf = _num(s["busy_rtf"], "{:.3f}*") if s.get("busy_rtf") is not None else _num(s["rtf"], "{:.3f}")
            lines.append(
                f"| {key} | {name} | {s['files'] - s['failed']}/{s['files']} | {_pct(s['wer'])} | {terms} "
                f"| {_num(eng.get('load_s'), '{:.1f}')} | {rtf} | {_num(eng.get('peak_gb'))} "
                f"| {s['repetition_loops']} | {s['bad_chars']} | {halluz} "
                f"| {_num(s.get('first_text_s_mean'))} | {_num(s.get('final_latency_s_mean'))} |"
            )
    lines.append("")
    lines.append("RTF = Rechenzeit / Audiodauer (* bei Streaming: Summe der step()-Zeiten). "
                 "Halluz. = Ausgaben bei leerer Referenz. TTFT = erster Text ab Stream-Beginn, "
                 "Latenz = letzter Audio-Chunk bis fertiger Text.")
    lines += ["", "| Engine | HF-ID | Disk GB | Kontext |", "|---|---|---:|---|"]
    for key, eng in result["engines"].items():
        info = eng.get("engine") or {}
        lines.append(f"| {key} | {info.get('hf_id', '–')} | {_num(eng.get('disk_gb'), '{:.1f}')} "
                     f"| {'mit Glossar' if info.get('context') else 'ohne'} |")
    return "\n".join(lines)


def markdown_per_file(result):
    keys = list(result["engines"])
    rows = {}
    for key in keys:
        for entry in result["engines"][key].get("files", []):
            cell = _pct(entry.get("wer")) if entry.get("ref_words") else ("leer ✓" if not normalize(entry.get("text") or "") else "HALLUZ.")
            if "error" in entry:
                cell = "Fehler"
            elif entry["flags"].get("repetition_loop"):
                cell += " ⟳"
            rows.setdefault(f"{entry['set']}/{entry['id']}", {})[key] = cell
    lines = ["| Datei | " + " | ".join(keys) + " |", "|---|" + "---:|" * len(keys)]
    for name, cells in rows.items():
        lines.append(f"| {name} | " + " | ".join(cells.get(k, "–") for k in keys) + " |")
    return "\n".join(lines)


# ─── Ablauf ───

def main():
    ap = argparse.ArgumentParser(description="Spracherkennungs-Pruefstand")
    ap.add_argument("--engines", default="default", help="Kommaliste, 'default' oder 'all' (siehe --list)")
    ap.add_argument("--sets", default=None, help="Kommaliste, Standard: alle Sets mit Aufnahmen")
    ap.add_argument("--list", action="store_true", help="Engines und Sets anzeigen")
    ap.add_argument("--no-warmup", action="store_true", help="ohne Aufwaermlauf vor der Messung")
    ap.add_argument("--no-unload-app", action="store_true", help="App-Server-Modelle vor grossen Modellen nicht freigeben")
    ap.add_argument("--timeout", type=float, default=3600, help="Sekunden pro Engine")
    ap.add_argument("--report", nargs="+", metavar="JSON",
                    help="nichts rechnen, nur Tabellen aus vorhandenen results/*.json (zusammengefuehrt)")
    args = ap.parse_args()

    if args.report:
        merged = {"engines": {}}
        for path in args.report:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            # Neu auswerten, damit geaenderte Kennzahlen auch fuer alte Laeufe gelten.
            by_key = {(f["set"], f["id"]): f for f in data["files"]}
            for raw in data["engines"].values():
                raw["summary"] = evaluate(raw, by_key, data.get("glossary_terms", []))
                if raw.get("disk_gb") is None and raw.get("engine"):
                    raw["disk_gb"] = model_disk_gb(raw["engine"]["hf_id"])
            merged["engines"].update(data["engines"])  # spaetere Dateien gewinnen
        print(markdown(merged))
        print("\nWER pro Datei (⟳ = Wiederholungsschleife):\n")
        print(markdown_per_file(merged))
        return 0

    if args.list:
        print("Engines:")
        for key, cls in ENGINES.items():
            marks = ", ".join(m for m, on in [("Standard", cls.default), ("Streaming", cls.streaming),
                                              ("mit Kontext", cls.context), ("gross", cls.big)] if on)
            print(f"  {key:26s} {cls.hf_id}  [{marks}]")
        print("Sets mit Aufnahmen:", ", ".join(available_sets()) or "keine")
        return 0

    sets = [s.strip() for s in args.sets.split(",")] if args.sets else available_sets()
    files = collect_files(sets)
    if not files:
        sys.exit("Keine Testdateien gefunden.")
    engine_keys = resolve_engines(args.engines)
    terms, terms_source = glossary_terms()
    files_by_key = {(f["set"], f["id"]): f for f in files}

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    RESULTS.mkdir(exist_ok=True)
    out_path = RESULTS / f"{stamp}.json"
    result = {
        "timestamp": stamp,
        "sets": sets,
        "glossary_source": terms_source,
        "glossary_terms": terms,
        "files": [{k: f[k] for k in ("set", "id", "wav", "reference")} for f in files],
        "engines": {},
    }
    print(f"{len(files)} Dateien aus {', '.join(sets)}; {len(terms)} Fachbegriffe aus {terms_source}")

    app_unloaded = False
    with tempfile.TemporaryDirectory() as tmp:
        files_json = Path(tmp) / "files.json"
        files_json.write_text(json.dumps([{k: f[k] for k in ("set", "id", "wav")} for f in files]), encoding="utf-8")

        for key in engine_keys:
            cls = ENGINES[key]
            if cls.big and not app_unloaded and not args.no_unload_app:
                print(f"App-Server-Modelle freigeben: {unload_app_models()}")
                app_unloaded = True
            print(f"\n== {key}  ({cls.hf_id})", flush=True)
            worker_out = Path(tmp) / f"{key}.json"
            cmd = [sys.executable, str(BENCH_DIR / "worker.py"), "--engine", key,
                   "--files", str(files_json), "--out", str(worker_out)]
            if args.no_warmup:
                cmd.append("--no-warmup")
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(cmd, timeout=args.timeout, env={**os.environ, "TOKENIZERS_PARALLELISM": "false"})
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                rc = "timeout"
            wall = time.perf_counter() - t0

            raw = json.loads(worker_out.read_text(encoding="utf-8")) if worker_out.exists() else {"files": []}
            if rc not in (0, 1) and "error" not in raw:
                raw["error"] = f"Worker beendet mit {rc}"
            raw["wall_s"] = wall
            raw["disk_gb"] = model_disk_gb(cls.hf_id)
            raw["summary"] = evaluate(raw, files_by_key, terms)
            result["engines"][key] = raw
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n" + markdown(result))
    print("\nWER pro Datei (⟳ = Wiederholungsschleife):\n")
    print(markdown_per_file(result))
    print(f"\nErgebnis: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
