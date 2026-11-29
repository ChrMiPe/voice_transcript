"""Fachbegriffe erkennen und richtig schreiben.

Die Spracherkennung kennt kein Fachvokabular: aus „Kubernetes" wird „Kuberneetes",
aus „Idempotenz" „Iddempotenz". Das LLM kann das nur raten, weil es den gemeinten
Begriff nicht kennt.

Statt jede Verhoerung einzeln zu pflegen, wird phonetisch verglichen: die Koelner
Phonetik ist das deutsche Gegenstueck zu Soundex und gibt aehnlich klingenden
Woertern denselben Code. „Kuberneetes" und „Kubernetes" fallen damit zusammen —
gepflegt wird eine Begriffsliste, keine Fehlerliste.

Dieselbe Liste geht zusaetzlich in den System-Prompt, damit das Modell im Kontext
nachziehen kann, was der phonetische Abgleich nicht erwischt.
"""
import json
import os
import re
from difflib import SequenceMatcher

from voice_transcript.applog import log
from voice_transcript.config import (
    GLOSSARY_FILE,
    GLOSSARY_MAX_WORDS,
    GLOSSARY_MIN_CHARS,
    GLOSSARY_MIN_SIMILARITY,
    GLOSSARY_PROMPT_MAX,
    WHISPER_PROMPT_MAX_CHARS,
)

_UMLAUTE = {
    "ä": "a", "ö": "o", "ü": "u", "ß": "ss",
    "à": "a", "á": "a", "â": "a", "é": "e", "è": "e", "ê": "e",
    "í": "i", "ì": "i", "ó": "o", "ò": "o", "ú": "u", "ù": "u",
}

_WORT = re.compile(r"[^\W\d_]+", re.UNICODE)


def _normalisieren(wort):
    wort = wort.lower()
    for quelle, ziel in _UMLAUTE.items():
        wort = wort.replace(quelle, ziel)
    return "".join(c for c in wort if "a" <= c <= "z")


def koelner_phonetik(wort):
    """Koelner Phonetik nach Postel (1969). Leerer String, wenn nichts codierbar ist.

    Beispiele: Müller -> 657, Wikipedia -> 3412, Breschnew -> 17863.
    """
    wort = _normalisieren(wort)
    if not wort:
        return ""

    ziffern = []
    laenge = len(wort)
    for i, zeichen in enumerate(wort):
        davor = wort[i - 1] if i > 0 else ""
        danach = wort[i + 1] if i + 1 < laenge else ""

        if zeichen in "aeijouy":
            code = "0"
        elif zeichen == "h":
            code = ""  # H bekommt keinen Code, beeinflusst aber die Nachbarn
        elif zeichen == "b":
            code = "1"
        elif zeichen == "p":
            code = "3" if danach == "h" else "1"
        elif zeichen in "dt":
            code = "8" if danach in "csz" else "2"
        elif zeichen in "fvw":
            code = "3"
        elif zeichen in "gkq":
            code = "4"
        elif zeichen == "c":
            if i == 0:
                code = "4" if danach in "ahkloqrux" else "8"
            elif davor in "sz":
                code = "8"
            else:
                code = "4" if danach in "ahkoqux" else "8"
        elif zeichen == "x":
            code = "8" if davor in "ckq" else "48"
        elif zeichen == "l":
            code = "5"
        elif zeichen in "mn":
            code = "6"
        elif zeichen == "r":
            code = "7"
        elif zeichen in "sz":
            code = "8"
        else:
            code = ""

        ziffern.append(code)

    folge = "".join(ziffern)

    # Gleiche Ziffern hintereinander zusammenfassen
    entdoppelt = []
    for ziffer in folge:
        if not entdoppelt or entdoppelt[-1] != ziffer:
            entdoppelt.append(ziffer)

    if not entdoppelt:
        return ""

    # Nullen fallen weg — ausser einer am Anfang
    return entdoppelt[0] + "".join(z for z in entdoppelt[1:] if z != "0")


# Ohne Kategorie angelegte Begriffe landen hier — auch die aus dem alten Format.
DEFAULT_CATEGORY = "Eigene"


def _leeres_glossar():
    return {"kategorien": [], "whisper": []}


def normalize_glossary(daten):
    """Bringt jedes bekannte Format auf {"kategorien": [...], "whisper": [...]}.

    Angenommen werden die alte Liste ["Kubernetes", ...], {"terms": [...]} und das
    neue Format mit Kategorien. Leere und doppelte Begriffe fallen weg (der erste
    gewinnt, ohne Ruecksicht auf Gross/Klein), "whisper" behaelt nur Begriffe, die
    es auch gibt.
    """
    if isinstance(daten, list):
        roh, whisper = [{"name": DEFAULT_CATEGORY, "begriffe": daten}], []
    elif isinstance(daten, dict) and isinstance(daten.get("kategorien"), list):
        roh, whisper = daten["kategorien"], daten.get("whisper") or []
    elif isinstance(daten, dict) and isinstance(daten.get("terms"), list):
        roh, whisper = [{"name": DEFAULT_CATEGORY, "begriffe": daten["terms"]}], []
    else:
        log("Glossar hat unerwartetes Format — erwartet wird eine Liste oder Kategorien")
        return _leeres_glossar()

    gesehen = set()
    kategorien = []
    for kat in roh:
        if not isinstance(kat, dict):
            continue
        name = str(kat.get("name") or DEFAULT_CATEGORY).strip() or DEFAULT_CATEGORY
        begriffe = []
        for term in kat.get("begriffe") or []:
            if not isinstance(term, str) or not term.strip():
                continue
            term = term.strip()
            if term.lower() in gesehen:
                continue
            gesehen.add(term.lower())
            begriffe.append(term)
        kategorien.append({"name": name, "begriffe": begriffe})

    alle = {t.lower(): t for k in kategorien for t in k["begriffe"]}
    markiert = []
    for term in whisper if isinstance(whisper, list) else []:
        if isinstance(term, str) and term.strip().lower() in alle:
            echt = alle[term.strip().lower()]
            if echt not in markiert:
                markiert.append(echt)
    return {"kategorien": kategorien, "whisper": markiert}


def load_glossary():
    """Glossar mit Kategorien. Fehler duerfen kein Diktat kosten."""
    if not os.path.exists(GLOSSARY_FILE):
        return _leeres_glossar()
    try:
        with open(GLOSSARY_FILE, "r", encoding="utf-8") as f:
            daten = json.load(f)
    except (OSError, ValueError) as e:
        log(f"Glossar nicht lesbar: {type(e).__name__}: {e}")
        return _leeres_glossar()
    return normalize_glossary(daten)


def save_glossary(glossar):
    """Schreibt das Glossar — ueber eine Zwischendatei, damit ein Diktat, das gerade
    liest, nie eine halbe Datei sieht. Rueckgabe: das gespeicherte Glossar."""
    sauber = normalize_glossary(glossar)
    tmp = GLOSSARY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sauber, f, ensure_ascii=False, indent=2)
    os.replace(tmp, GLOSSARY_FILE)
    return sauber


def terms_of(glossar):
    """Alle Begriffe in der Reihenfolge der Kategorien."""
    return [t for k in glossar["kategorien"] for t in k["begriffe"]]


def load_terms():
    """Begriffsliste aus der Konfiguration, ueber alle Kategorien."""
    return terms_of(load_glossary())


def whisper_order(glossar):
    """Reihenfolge fuer den Whisper-Hinweis: markierte zuerst, dann reihum.

    Whisper liest nur ~700 Zeichen. Bei einem grossen Glossar entscheidet also die
    Reihenfolge, was ankommt. Markierte Begriffe (im Fenster mit Stern) haben
    Vorrang; der Rest wird reihum aus den Kategorien aufgefuellt, damit kein
    Fachgebiet leer ausgeht, nur weil es weiter hinten steht.
    """
    markiert = list(glossar.get("whisper") or [])
    schon = {t.lower() for t in markiert}
    # Kleingeschriebenes („asynchron", „künstliche Intelligenz") nur mit Stern:
    # solche Woerter kennt Whisper ohnehin, und der Hinweis praegt den Stil der
    # Ausgabe mit — der Platz gehoert Begriffen, die es sonst verhoert.
    reihen = [[t for t in k["begriffe"] if t.lower() not in schon and t[:1].isupper()]
              for k in glossar["kategorien"]]
    reihum = []
    for i in range(max((len(r) for r in reihen), default=0)):
        reihum += [r[i] for r in reihen if i < len(r)]
    return markiert + reihum


def _index(terms):
    """Phonetischer Index: Code -> alle Begriffe mit diesem Code.

    Der Code entsteht aus dem Begriff *ohne* Leerzeichen. Das ist der Kniff, mit
    dem beide Richtungen funktionieren: „Active Directory" wird als zwei Woerter
    gesprochen und als zwei erkannt, „Bilanzkreis" ist ein Wort, wird aber gern als
    „bilanz kreis" erkannt. Wuerde nach Wortanzahl gruppiert, faende man jeweils nur
    eine der beiden Faelle.

    Zu kurze Begriffe bleiben draussen: die Koelner Phonetik ist grob, und bei drei
    Buchstaben kollidiert ein Begriff mit halb Deutschland.

    Mehrere Begriffe koennen denselben Code haben („Idempotenz" und „idempotent").
    Deshalb eine Liste — welcher gemeint ist, entscheidet spaeter die Aehnlichkeit
    der Schreibweise.
    """
    index = {}
    for term in terms:
        if len(_normalisieren(term)) < GLOSSARY_MIN_CHARS:
            continue
        code = koelner_phonetik(term)
        if not code:
            continue
        index.setdefault(code, []).append(term)
    return index


def _bester_treffer(kandidat, terms):
    """Der aehnlichste Begriff aus der Kandidatenliste, oder None.

    Der phonetische Code fasst grosszuegig zusammen; die Schreibweise muss
    zusaetzlich aehnlich sein, sonst wird aus einem Zufallstreffer ein Fachbegriff,
    den niemand gesagt hat.
    """
    normalisiert = _normalisieren(kandidat)
    bester, bestwert = None, 0.0
    for term in terms:
        wert = SequenceMatcher(None, normalisiert, _normalisieren(term)).ratio()
        if wert > bestwert:
            bester, bestwert = term, wert
    if bestwert < GLOSSARY_MIN_SIMILARITY:
        return None
    return bester


def correct(text, terms=None):
    """Schreibt phonetisch passende Stellen auf die Glossar-Begriffe um."""
    if not text:
        return text

    terms = load_terms() if terms is None else terms
    if not terms:
        return text

    index = _index(terms)
    if not index:
        return text

    treffer = [(m.start(), m.end(), m.group()) for m in _WORT.finditer(text)]
    if not treffer:
        return text

    ersetzungen = []
    verbraucht = set()

    # Laengere Wortgruppen zuerst: sonst verbraucht „bilanz" allein die Stelle,
    # bevor „bilanz kreis" ueberhaupt geprueft wird.
    for anzahl in range(GLOSSARY_MAX_WORDS, 0, -1):
        for i in range(len(treffer) - anzahl + 1):
            if any(j in verbraucht for j in range(i, i + anzahl)):
                continue

            gruppe = treffer[i:i + anzahl]
            # Nur ueber Leerzeichen hinweg zusammenfassen — Satzzeichen dazwischen
            # bedeuten, dass es kein zusammenhaengender Begriff ist.
            if any(
                text[gruppe[k][1]:gruppe[k + 1][0]].strip()
                for k in range(anzahl - 1)
            ):
                continue

            kandidat = " ".join(w for _, _, w in gruppe)
            term = _bester_treffer(kandidat, index.get(koelner_phonetik(kandidat), []))
            if term is None:
                continue

            if kandidat != term:
                ersetzungen.append((gruppe[0][0], gruppe[-1][1], term))
            verbraucht.update(range(i, i + anzahl))

    if not ersetzungen:
        return text

    # Von hinten ersetzen, damit die Positionen davor gueltig bleiben.
    for start, ende, term in sorted(ersetzungen, reverse=True):
        log(f"Glossar: „{text[start:ende]}“ -> „{term}“")
        text = text[:start] + term + text[ende:]

    return text


def whisper_prompt(terms=None):
    """Vokabular-Hinweis fuer Whispers initial_prompt.

    Whisper konditioniert die Dekodierung auf diesen Text — deshalb eine schlichte
    Aufzaehlung und keine Anweisung: das Modell setzt hier keine Regeln um, es
    erwartet nur, solche Woerter zu hoeren. Gemessen hebt das die Trefferquote von
    8/10 auf 10/10 Fachbegriffe, ohne messbaren Zeitaufwand.

    Die Laenge ist begrenzt, und das ist keine Vorsichtsmassnahme: Whisper nimmt nur
    die letzten ~224 Tokens des Prompts. Ein zu langer Hinweis verliert also seinen
    Anfang — gemessen 8/10 Begriffe, genau wie *ohne* jeden Hinweis. Lieber weniger
    Begriffe mitschicken und das protokollieren als stumm wirkungslos werden.
    """
    if terms is None:
        terms = whisper_order(load_glossary())
    passend = whisper_selection(terms)
    if not passend:
        return ""
    if len(passend) < len(terms):
        _kuerzung_melden(len(passend), len(terms))
    return WHISPER_HEAD + ", ".join(passend) + WHISPER_TAIL


WHISPER_HEAD, WHISPER_TAIL = "Fachbegriffe: ", "."
_gemeldet = None


def whisper_selection(terms):
    """Die Begriffe, die in den Whisper-Hinweis passen, in gegebener Reihenfolge."""
    budget = WHISPER_PROMPT_MAX_CHARS - len(WHISPER_HEAD) - len(WHISPER_TAIL)
    passend, laenge = [], 0
    for term in terms or []:
        zusatz = len(term) + (2 if passend else 0)
        if laenge + zusatz > budget:
            break
        passend.append(term)
        laenge += zusatz
    return passend


def _kuerzung_melden(passend, gesamt):
    """Einmal pro Aenderung ins Log, nicht bei jedem Diktat."""
    global _gemeldet
    if _gemeldet == (passend, gesamt):
        return
    _gemeldet = (passend, gesamt)
    log(
        f"Whisper-Hinweis auf {passend} von {gesamt} Begriffen gekuerzt "
        f"(Grenze {WHISPER_PROMPT_MAX_CHARS} Zeichen) — markierte zuerst, dann reihum"
    )


def prompt_section(terms=None):
    """Glossar-Absatz fuer den System-Prompt, oder leerer String ohne Begriffe."""
    terms = load_terms() if terms is None else terms
    if not terms:
        return ""

    auswahl = terms[:GLOSSARY_PROMPT_MAX]
    return (
        "\n\nFachbegriffe, die vorkommen koennen:\n"
        + ", ".join(auswahl)
        + "\nKorrigiere ihre Schreibweise, wenn sie erkennbar gemeint sind. Setze "
        "KEINEN dieser Begriffe ein, wenn er nicht gesagt wurde."
    )
