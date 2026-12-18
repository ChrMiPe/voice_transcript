"""Menüleisten-Icon: passt in jede Leiste, springt nicht in der Breite, sagt, was ist.

Auf dem OLED-Monitor (3440 x 1440, 1x, Leiste 30 pt) schnitt die Leiste das 19 pt
hohe Icon oben und unten ab. Der Statusbutton skaliert nicht, er schneidet —
deshalb steht die Grenze hier als Test und nicht als Hoffnung.
"""
from AppKit import NSBitmapImageRep, NSCalibratedRGBColorSpace, NSGraphicsContext, NSMakeRect

from voice_transcript.menubar import (
    ATTENTION_IMAGE,
    PULSE_FRAMES,
    SYMBOL_IMAGES,
    TOOLTIP_STATES,
    WAVE_FRAMES,
    status_tooltip,
)
from voice_transcript.hotkey import format_hotkey

MAX_HOEHE = 16


def _alle_icons():
    bilder = list(SYMBOL_IMAGES.values()) + PULSE_FRAMES + WAVE_FRAMES + [ATTENTION_IMAGE]
    # Fehlt ein Bild, fiele die App auf die alten PNGs zurueck — das waere hier ein
    # stiller Rueckschritt, kein bestandener Test.
    assert all(b is not None for b in bilder)
    return bilder


def _deckende_pixel(bild):
    """Zeichnet das Bild in eine Bitmap (2x) und zaehlt Pixel mit Farbe."""
    w, h = int(bild.size().width), int(bild.size().height)
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, w * 2, h * 2, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0)
    rep.setSize_((w, h))
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    bild.drawInRect_(NSMakeRect(0, 0, w, h))
    NSGraphicsContext.restoreGraphicsState()
    return sum(1 for y in range(h * 2) for x in range(w * 2)
               if rep.colorAtX_y_(x, y).alphaComponent() > 0.05)


def test_jedes_icon_hoechstens_16_pt():
    for bild in _alle_icons():
        assert bild.size().height <= MAX_HOEHE


def test_alle_icons_gleich_gross():
    groessen = {(b.size().width, b.size().height) for b in _alle_icons()}
    assert len(groessen) == 1, groessen


def test_icons_zeigen_etwas():
    # Die Leinwand zeichnet erst beim Anzeigen. Ein Fehler im Zeichen-Handler fiele
    # sonst erst in der Menueleiste auf — als leere Stelle.
    for bild in [SYMBOL_IMAGES["idle"], SYMBOL_IMAGES["recording"], PULSE_FRAMES[0],
                 WAVE_FRAMES[-1], ATTENTION_IMAGE]:
        assert _deckende_pixel(bild) > 20


def test_tooltip_je_zustand_ohne_hotkey():
    erwartet = {
        "idle": "Voice Transcript · Bereit",
        "recording": "Voice Transcript · Aufnahme läuft",
        "transcribing": "Voice Transcript · Wird erkannt …",
        "processing": "Voice Transcript · Wird bereinigt …",
    }
    assert set(erwartet) == set(TOOLTIP_STATES)
    for state, text in erwartet.items():
        assert status_tooltip(state) == text

    # In Ruhe nennt der Tooltip den Grund fuer den orangen Punkt …
    assert status_tooltip("idle", "Bedienungshilfen fehlen") == \
        "Voice Transcript · Bedienungshilfen fehlen"
    assert status_tooltip("idle", "LLM nicht erreichbar") == \
        "Voice Transcript · LLM nicht erreichbar"
    # … waehrend eines Diktats zaehlt dessen Zustand, wie beim Icon.
    assert status_tooltip("recording", "Bedienungshilfen fehlen") == \
        "Voice Transcript · Aufnahme läuft"

    hotkey = format_hotkey("d", ["option", "command"])
    for state in TOOLTIP_STATES:
        for grund in (None, "Bedienungshilfen fehlen"):
            text = status_tooltip(state, grund)
            assert hotkey not in text
            assert not any(zeichen in text for zeichen in "⌘⌥⌃⇧")
