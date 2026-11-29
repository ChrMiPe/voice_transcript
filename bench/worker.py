"""Eine Engine in einem eigenen Prozess: laden, aufwaermen, alle Dateien transkribieren.

Wird von run.py aufgerufen — eigener Prozess pro Engine, damit der Spitzenspeicher
sauber ist und nichts von der vorherigen Engine liegen bleibt.

    python worker.py --engine whisper-turbo --files files.json --out out.json
"""
import argparse
import json
import resource
import sys
import tempfile
import time
import traceback
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engines import ENGINES, SAMPLE_RATE, glossary_terms, load_audio  # noqa: E402

GB = 1024**3


def _warmup_clip(wav_path, seconds=3.0):
    """Die ersten Sekunden der ersten Datei: kompiliert Kernel, ohne in die Messung zu gehen."""
    audio = load_audio(wav_path)[: int(SAMPLE_RATE * seconds)]
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    with wave.open(tmp.name, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return tmp.name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--files", required=True, help="JSON-Liste aus {set, id, wav}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-warmup", action="store_true")
    args = ap.parse_args()

    import mlx.core as mx

    engine = ENGINES[args.engine]()
    files = json.loads(Path(args.files).read_text(encoding="utf-8"))
    terms, terms_source = glossary_terms()
    context_terms = terms if engine.context else None
    out = {"engine": engine.info(), "files": [], "glossary_source": terms_source}

    def save():
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    try:
        mx.reset_peak_memory()
        t0 = time.perf_counter()
        engine.load()
        out["load_s"] = time.perf_counter() - t0
        out["peak_after_load_gb"] = mx.get_peak_memory() / GB
        out["active_after_load_gb"] = mx.get_active_memory() / GB

        if files and not args.no_warmup:
            clip = _warmup_clip(files[0]["wav"])
            t0 = time.perf_counter()
            engine.transcribe(clip, context_terms)
            out["warmup_s"] = time.perf_counter() - t0
            Path(clip).unlink(missing_ok=True)

        for f in files:
            audio_s = len(load_audio(f["wav"])) / SAMPLE_RATE
            entry = {**f, "audio_s": audio_s}
            try:
                entry.update(engine.transcribe(f["wav"], context_terms))
            except Exception as e:  # eine kaputte Datei soll nicht den ganzen Lauf kosten
                entry["error"] = f"{type(e).__name__}: {e}"
                entry["traceback"] = traceback.format_exc()
            entry["peak_so_far_gb"] = mx.get_peak_memory() / GB
            out["files"].append(entry)
            print(f"  {f['set']}/{f['id']}: {entry.get('text', entry.get('error'))!r:.120}", flush=True)
            save()
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
        out["traceback"] = traceback.format_exc()
        print(out["traceback"], file=sys.stderr, flush=True)

    out["peak_gb"] = mx.get_peak_memory() / GB
    # macOS liefert ru_maxrss in Bytes. MLX-Puffer zaehlen nur teilweise mit.
    out["max_rss_gb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / GB
    out["versions"] = _versions()
    save()
    return 1 if "error" in out else 0


def _versions():
    from importlib.metadata import PackageNotFoundError, version

    result = {"python": sys.version.split()[0]}
    for pkg in ["mlx", "mlx-audio", "mlx-whisper", "mlx-lm", "transformers"]:
        try:
            result[pkg] = version(pkg)
        except PackageNotFoundError:
            pass
    return result


if __name__ == "__main__":
    sys.exit(main())
