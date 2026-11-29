"""Einen Messlauf mit den aktuellen Referenzen neu auswerten — ohne Modelle.

Die Ergebnisdatei enthaelt jede Ausgabe. Aendern sich Referenzen (etwa weil frei
diktiert statt vorgelesen wurde) oder die Normalisierung, reicht es, neu zu
rechnen:

    uv run python auswerten.py results/<lauf>.json [--set vorlesen]

Zusaetzlich zur WER:
- CER ohne Leerzeichen: unempfindlich fuer „Viertelstunden-Raster" vs.
  „Viertelstundenraster".
- Fachwoerter ausserhalb des Glossars: was ein Modell ohne Hinweis erkennt.
"""
import argparse
import json
import os

import metrics

# Fachwoerter des Vorlese-Sets, die NICHT im Glossar der App stehen.
OHNE_GLOSSAR = [
    "Wärmepumpe", "Blockheizkraftwerk", "Jahresarbeitszahl", "Spitzenlast",
    "Marktlokation", "Redispatch", "Regelenergie", "Smart Meter Gateway",
    "Messstellenbetreiber", "Viertelstundenraster", "Foundation Model", "MSTL",
    "Traces", "Logs", "asynchron", "geloggt",
]


def referenz(eintrag):
    """Aktuelle Referenz aus dem Test-Set, sonst die im Lauf gespeicherte."""
    pfad = eintrag["wav"][:-4] + ".txt"
    if os.path.exists(pfad):
        with open(pfad, encoding="utf-8") as f:
            return f.read().strip()
    return eintrag.get("reference") or ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lauf")
    ap.add_argument("--set", default="vorlesen")
    args = ap.parse_args()

    with open(args.lauf, encoding="utf-8") as f:
        daten = json.load(f)
    glossar = daten.get("glossary_terms") or []

    zeilen = []
    for name, engine in daten["engines"].items():
        fehler = woerter = 0
        cer_summe = cer_n = 0
        g_soll = g_ist = o_soll = o_ist = 0
        verpasst = []
        for e in engine["files"]:
            if e["set"] != args.set:
                continue
            ref, hyp = referenz(e), e.get("text") or ""
            r, h = metrics.normalize(ref), metrics.normalize(hyp)
            n, w, _ = metrics.word_errors(r, h)
            fehler, woerter = fehler + n, woerter + w
            cer = metrics.char_error_rate(r, h)
            if cer is not None:
                cer_summe, cer_n = cer_summe + cer * len(r.replace(" ", "")), cer_n + len(r.replace(" ", ""))
            soll, ist = metrics.term_hits(glossar, ref, hyp)
            g_soll, g_ist = g_soll + len(soll), g_ist + len(ist)
            soll, ist = metrics.term_hits(OHNE_GLOSSAR, ref, hyp)
            o_soll, o_ist = o_soll + len(soll), o_ist + len(ist)
            verpasst += [t for t in soll if t not in ist]
        rtf = (engine.get("summary") or {}).get(args.set, {}).get("rtf")
        zeilen.append((fehler / max(woerter, 1), cer_summe / max(cer_n, 1), name,
                       f"{g_ist}/{g_soll}", f"{o_ist}/{o_soll}", rtf, verpasst))

    print(f"\n| Engine | WER | CER | Glossar | ohne Glossar | RTF | verpasst (ohne Glossar) |")
    print("|---|---:|---:|---:|---:|---:|---|")
    for wer, cer, name, g, o, rtf, verpasst in sorted(zeilen):
        rtf_s = f"{rtf:.3f}" if isinstance(rtf, (int, float)) else "–"
        print(f"| {name} | {wer:.1%} | {cer:.1%} | {g} | {o} | {rtf_s} | {', '.join(verpasst) or '–'} |")


if __name__ == "__main__":
    main()
