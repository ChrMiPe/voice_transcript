"""Wo das Panel aufgeht: mittig unter dem Icon, auf dessen Bildschirm, nie darueber hinaus.

Masse wie gemessen: MacBook mit Notch (1710 x 1107, Leiste 34 pt), daneben ein
OLED 3440 x 1440 und ein 2560 x 1440 rechts davon (Leiste je 30 pt, das
Statusfenster ist trotzdem 34 pt hoch und ragt unten 2 pt heraus).
"""
from voice_transcript.panel import HEIGHT, PANEL_GAP, PANEL_MARGIN, WIDTH, panel_frame

GROESSE = (WIDTH, HEIGHT)
MACBOOK = (0, 0, 1710, 1073)
OLED = (0, 0, 3440, 1410)
RECHTS = (3440, 0, 2560, 1410)


def _innerhalb(rahmen, sichtbar):
    x, y, w, h = rahmen
    vx, vy, vw, vh = sichtbar
    return vx <= x and x + w <= vx + vw and vy <= y and y + h <= vy + vh


def test_mittig_unter_dem_icon():
    icon = (1000, 1073, 30, 34)
    x, y, w, h = panel_frame(icon, MACBOOK, GROESSE)
    assert (w, h) == GROESSE
    assert x + w / 2 == 1015
    assert y + h == 1073 - PANEL_GAP


def test_unter_der_leiste_auch_wenn_das_statusfenster_herausragt():
    icon = (2617, 1408, 31, 34)
    _x, y, _w, h = panel_frame(icon, OLED, GROESSE)
    assert y + h == 1408 - PANEL_GAP


def test_ausgeblendete_leiste():
    # Sichtbarer Bereich bis ganz oben: dann zaehlt die Unterkante des Statusfensters.
    icon = (1000, 1073, 30, 34)
    _x, y, _w, h = panel_frame(icon, (0, 0, 1710, 1107), GROESSE)
    assert y + h == 1073 - PANEL_GAP


def test_icon_ganz_rechts_schiebt_nach_links():
    icon = (1690, 1073, 20, 34)
    x, _y, w, _h = panel_frame(icon, MACBOOK, GROESSE)
    assert x + w == 1710 - PANEL_MARGIN


def test_icon_ganz_links_schiebt_nach_rechts():
    icon = (4, 1073, 30, 34)
    x, _y, _w, _h = panel_frame(icon, MACBOOK, GROESSE)
    assert x == PANEL_MARGIN


def test_auf_dem_zweiten_bildschirm():
    icon = (5900, 1408, 30, 34)
    rahmen = panel_frame(icon, RECHTS, GROESSE)
    assert _innerhalb(rahmen, RECHTS)
    assert not _innerhalb(rahmen, OLED)
    assert rahmen[0] + rahmen[2] == 3440 + 2560 - PANEL_MARGIN


def test_bildschirm_links_mit_negativen_koordinaten():
    links = (-1920, 0, 1920, 1050)
    icon = (-700, 1050, 30, 24)
    rahmen = panel_frame(icon, links, GROESSE)
    assert _innerhalb(rahmen, links)
    assert rahmen[0] + rahmen[2] / 2 == -685


def test_immer_im_sichtbaren_bereich():
    for sichtbar in (MACBOOK, OLED, RECHTS):
        vx, vy, vw, vh = sichtbar
        for ix in range(int(vx), int(vx + vw), 37):
            rahmen = panel_frame((ix, vy + vh, 30, 34), sichtbar, GROESSE)
            assert _innerhalb(rahmen, sichtbar), (sichtbar, ix, rahmen)
