"""Kleine reine Funktionen hinter Pille und Panel.

Keine Darstellung — die ist offscreen gerendert und mit dem Entwurf in Claude
Design verglichen worden. Hier steht, was sich lautlos verschlechtern koennte:
falsche Tage in der Historie, ein Pegel, der nie ausschlaegt, ein Wort zu viel.
"""
from datetime import date

from voice_transcript.main import empty_hint
from voice_transcript.menubar import day_label, llm_name
from voice_transcript.panel import group_by_day
from voice_transcript.pill import format_done, smooth_level
from voice_transcript.recorder import LEVEL_FLOOR_DB, level_from_db


# ─── Pegel ───

def test_stille_ruht_und_sprache_fuellt():
    assert level_from_db(-160) == 0.0
    assert level_from_db(LEVEL_FLOOR_DB) == 0.0
    assert level_from_db(0) == 1.0
    # Normale Sprache am eingebauten Mikrofon (-35 bis -10 dB) soll sichtbar
    # ausschlagen, nicht bei wenigen Prozent kleben.
    assert 0.3 < level_from_db(-35) < level_from_db(-10) <= 1.0


def test_kaputter_pegel_ist_stille():
    assert level_from_db(None) == 0.0
    assert level_from_db(float("nan")) == 0.0
    assert level_from_db("quatsch") == 0.0


def test_pegel_steigt_schnell_und_faellt_langsam():
    hoch = smooth_level(0.0, 1.0)
    runter = 1.0 - smooth_level(1.0, 0.0)
    assert hoch > runter > 0


# ─── Pille ───

def test_ausgang_mit_deutschem_komma_und_einzahl():
    assert format_done(42, 4.62) == "42 Wörter · 4,6 s"
    assert format_done(1, None) == "1 Wort"
    assert format_done(None, 12.0) == "12,0 s"


def test_hinweis_wenn_nichts_erkannt():
    assert empty_hint("Keine Aufnahme entstanden") == "Zu kurz"
    assert empty_hint("Aufnahme nicht startbar — Mikrofon-Zugriff pruefen") == "Mikrofon-Zugriff prüfen"
    assert empty_hint(None) == "Mikrofon stumm?"


# ─── Panel ───

def test_tage_der_historie():
    heute = date(2026, 11, 29)
    assert day_label(date(2026, 11, 29), heute) == "Heute"
    assert day_label(date(2026, 11, 28), heute) == "Gestern"
    assert day_label(date(2026, 11, 27), heute) == "Fr., 27. Nov."
    assert day_label(date(2026, 3, 2), heute) == "Mo., 2. März"
    assert day_label(None, heute) == ""


def test_gruppen_folgen_der_reihenfolge():
    eintraege = [{"day": "Heute"}, {"day": "Heute"}, {"day": "Gestern"}, {"day": "Heute"}]
    gruppen = group_by_day(eintraege)
    assert [tag for tag, _ in gruppen] == ["Heute", "Gestern", "Heute"]
    assert [i for i, _ in gruppen[0][1]] == [0, 1]


def test_kurzname_des_sprachmodells():
    assert llm_name("mlx-community/gemma-4-e4b-it-4bit") == "Gemma 4"
    assert llm_name("mlx-community/Qwen3-4B-4bit") == "Qwen3"
