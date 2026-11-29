"""Kennzahlen: WER nach Normalisierung, Fachbegriff-Trefferquote, Robustheits-Flags.

Bewusst ohne Zahlwort-Normalisierung: „5" gegen „fünf" zaehlt als Fehler. Fuer
Diktate ist die Schreibweise Teil des Ergebnisses, und alle Modelle werden gleich
behandelt.
"""
import re
import unicodedata

import jiwer

# Apostrophe verschwinden ohne Luecke („geht's" -> „gehts"), alle anderen Satz-
# und Sonderzeichen (inkl. „“ ‚‘ »« – — -) werden zu Leerzeichen, damit
# „Pull-Request" und „Pull Request" gleich zaehlen.
_APOSTROPHE = "'’ʼ`´"
_LOOP_MIN = 5


# Schreibvarianten, die dasselbe Wort sind — sonst entscheidet die Formatierung
# des Modells statt des Gehoerten. Zahlwort gegen Ziffer bleibt bewusst ein Fehler.
_ABKUERZUNGEN = {"bzw": "beziehungsweise", "ca": "circa", "ms": "millisekunden"}


def normalize(text):
    text = unicodedata.normalize("NFC", text or "").lower().replace("%", " prozent ")
    out = []
    for ch in text:
        if ch in _APOSTROPHE:
            continue
        cat = unicodedata.category(ch)
        if cat[0] in "PSZC":  # Satzzeichen, Symbole, Trenner, Steuerzeichen
            out.append(" ")
        else:
            out.append(ch)
    return " ".join(_ABKUERZUNGEN.get(w, w) for w in "".join(out).split())


def char_error_rate(reference, hypothesis):
    """Zeichenfehlerrate ohne Leerzeichen, auf normalisierten Texten.

    Unempfindlich dafuer, ob ein Modell „Viertelstunden-Raster" oder
    „Viertelstundenraster" schreibt — die WER zaehlt das als zwei Fehler.
    """
    ref = reference.replace(" ", "")
    if not ref:
        return None
    return jiwer.cer(ref, hypothesis.replace(" ", "")) if hypothesis.strip() else 1.0


def word_errors(reference, hypothesis):
    """(Fehler, Referenzwoerter, Details) fuer ein Paar normalisierter Texte."""
    ref_words = reference.split()
    if not ref_words:
        return 0, 0, None
    if not hypothesis.split():
        return len(ref_words), len(ref_words), {
            "substitutions": 0, "deletions": len(ref_words), "insertions": 0,
        }
    out = jiwer.process_words(reference, hypothesis)
    errors = out.substitutions + out.deletions + out.insertions
    return errors, len(ref_words), {
        "substitutions": out.substitutions,
        "deletions": out.deletions,
        "insertions": out.insertions,
    }


def _term_pattern(term):
    norm = normalize(term)
    return re.compile(r"(?<!\w)" + re.escape(norm) + r"(?!\w)") if norm else None


def term_hits(terms, reference, hypothesis):
    """Glossarbegriffe in der Referenz und welche davon die Hypothese auch enthaelt.

    Pro Datei zaehlt jeder Begriff einmal (Vorkommen ja/nein), case-insensitiv,
    als ganzes Wort bzw. ganze Wortgruppe, nach derselben Normalisierung wie die WER.
    """
    ref_n, hyp_n = normalize(reference), normalize(hypothesis)
    expected, found = [], []
    for term in terms:
        pattern = _term_pattern(term)
        if pattern is None or not pattern.search(ref_n):
            continue
        expected.append(term)
        if pattern.search(hyp_n):
            found.append(term)
    return expected, found


def repetition_loop(text, max_phrase=4):
    """Laengste direkte Wiederholung, wenn sie >= 5-mal hintereinander vorkommt, sonst None.

    Geprueft werden einzelne Woerter („ja ja ja ja ja") und Wortgruppen bis zu vier
    Woertern („wenn sie wollen, wenn sie wollen, …") — Sprachmodelle verfangen sich
    meist in Phrasen, nicht in Einzelwoertern.
    """
    words = normalize(text).split()
    best = None
    for n in range(1, max_phrase + 1):
        for start in range(n):
            run, i = 1, start
            while i + 2 * n <= len(words):
                if words[i:i + n] == words[i + n:i + 2 * n]:
                    run += 1
                    if run >= _LOOP_MIN and (best is None or run * n > best["count"] * len(best["phrase"].split())):
                        best = {"phrase": " ".join(words[i:i + n]), "count": run}
                else:
                    run = 1
                i += n
    return best


def bad_characters(text):
    """Ersatzzeichen U+FFFD und nicht druckbare Zeichen (ausser Leerraum)."""
    bad = sorted({c for c in (text or "") if c == "�" or (not c.isprintable() and not c.isspace())})
    return [f"U+{ord(c):04X}" for c in bad]


def flags(text, reference):
    result = {}
    loop = repetition_loop(text)
    if loop:
        result["repetition_loop"] = loop
    bad = bad_characters(text)
    if bad:
        result["bad_chars"] = bad
    if not normalize(reference) and normalize(text):
        result["hallucination"] = True
    return result
