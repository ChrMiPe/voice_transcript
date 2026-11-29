"""Das Fenster „Fachbegriffe": was ein Klick mit der Datei macht.

Gegen eine temporaere glossary.json — die echte bleibt unberuehrt. Die Darstellung
ist offscreen gerendert und mit dem Entwurf in Claude Design verglichen worden;
hier zaehlt, dass jede Aktion richtig gespeichert wird und ⌘Z zurueckholt.
"""
import pytest

pytest.importorskip("AppKit")
from AppKit import NSApplication  # noqa: E402

NSApplication.sharedApplication()

from voice_transcript import glossary, glossary_window  # noqa: E402


class Absender:
    """Steht fuer den geklickten Knopf: Zeile ueber tag(), Kategorie ueber representedObject()."""

    def __init__(self, tag=0, objekt=None):
        self._tag, self._objekt = tag, objekt

    def tag(self):
        return self._tag

    def representedObject(self):
        return self._objekt


@pytest.fixture
def fenster(tmp_path, monkeypatch):
    monkeypatch.setattr(glossary, "GLOSSARY_FILE", str(tmp_path / "glossary.json"))
    glossary.save_glossary({"kategorien": [
        {"name": "KI", "begriffe": ["Embedding", "Tokenizer"]},
        {"name": "Leer", "begriffe": []},
        {"name": "Eigene", "begriffe": []},
    ], "whisper": []})
    gemeldet = []
    c = glossary_window.make_glossary_window(on_change=gemeldet.append)
    c.gemeldet = gemeldet
    c.data = glossary.load_glossary()
    c.kat = "KI"
    c._reload(keep_selection=False)
    return c


def _zeile(c, begriff):
    return [t for t, _ in c.rows].index(begriff)


def test_hinzufuegen_landet_vorn_in_der_kategorie(fenster):
    fenster.add_field.setStringValue_("Fine-Tuning")
    fenster.addTerm_(None)

    gespeichert = glossary.load_glossary()
    assert gespeichert["kategorien"][0]["begriffe"][0] == "Fine-Tuning"
    assert fenster.gemeldet == [3]
    assert str(fenster.add_field.stringValue()) == ""


def test_doppelter_begriff_wird_gezeigt_statt_angelegt(fenster):
    fenster.add_field.setStringValue_("embedding")
    fenster.addTerm_(None)

    assert glossary.load_terms() == ["Embedding", "Tokenizer"]
    assert str(fenster.search.stringValue()) == "Embedding"


def test_in_alle_angelegtes_geht_nach_eigene(fenster):
    fenster.kat = glossary_window.ALLE
    fenster._reload()
    fenster.add_field.setStringValue_("Projektname X")
    fenster.addTerm_(None)

    eigene = next(k for k in glossary.load_glossary()["kategorien"] if k["name"] == "Eigene")
    assert eigene["begriffe"] == ["Projektname X"]


def test_stern_schickt_zuerst_an_whisper_und_zurueck(fenster):
    fenster.toggleStar_(Absender(_zeile(fenster, "Tokenizer")))
    assert glossary.load_glossary()["whisper"] == ["Tokenizer"]

    fenster.toggleStar_(Absender(_zeile(fenster, "Tokenizer")))
    assert glossary.load_glossary()["whisper"] == []


def test_loeschen_laesst_sich_rueckgaengig_machen(fenster):
    fenster.toggleStar_(Absender(_zeile(fenster, "Embedding")))
    um = fenster.window.undoManager()
    um.setGroupsByEvent_(False)  # im Test gibt es keine Ereignisschleife, die gruppiert
    um.beginUndoGrouping()
    fenster.deleteTerm_(Absender(_zeile(fenster, "Embedding")))
    um.endUndoGrouping()
    assert glossary.load_terms() == ["Tokenizer"]
    assert glossary.load_glossary()["whisper"] == []

    um.undo()

    assert glossary.load_terms() == ["Embedding", "Tokenizer"]
    assert glossary.load_glossary()["whisper"] == ["Embedding"]


def test_suche_geht_ueber_alle_kategorien(fenster):
    fenster.kat = "Leer"
    fenster.search.setStringValue_("token")
    fenster.searchChanged_(None)
    assert fenster.rows == [("Tokenizer", "KI")]


def test_leere_kategorie_loeschen(fenster):
    fenster.deleteCategory_(Absender(objekt="Leer"))
    assert [k["name"] for k in glossary.load_glossary()["kategorien"]] == ["KI", "Eigene"]


def test_eigene_mit_inhalt_bleibt(fenster):
    """„Eigene" ist das Auffangbecken — mit Inhalt geloescht, wuessten die Begriffe
    nicht wohin."""
    fenster.data["kategorien"][2]["begriffe"].append("Projektname X")
    fenster._save()
    fenster.deleteCategory_(Absender(objekt="Eigene"))
    assert "Projektname X" in glossary.load_terms()


def test_markierte_die_nicht_mehr_passen_werden_gemeldet(fenster):
    lang = [f"Sehr langer markierter Fachbegriff Nummer {i}" for i in range(30)]
    fenster.data["kategorien"][0]["begriffe"] += lang
    fenster.data["whisper"] = lang
    fenster._save()
    assert "passen nicht mehr" in str(fenster.chars_label.stringValue())
    assert fenster.meter.warnung
