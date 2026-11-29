"""Popover-Panel am Menüleisten-Icon.

Entwurf: Claude Design, Canvas „Voice Transcript Design“, Zeichenfläche „Panel“.

Ersetzt das NSMenu beim Linksklick durch ein kleines Fenster: Diktier-Taste,
Historie nach Tagen, eine Fusszeile. Der Rechtsklick zeigt weiter das gewohnte
Menü — der Code dafuer bleibt in menubar.py.

Reine Darstellung. Was angezeigt wird und was ein Klick bewirkt, liefert der
Delegate (VoiceTranscriptApp) ueber die panel_*-Methoden.

Entscheidungen:

- Die Diktier-Taste zeichnet sich selbst und zeigt, was im Zustand zaehlt: in Ruhe
  den Hotkey als Tastenkappen, bei der Aufnahme den Live-Pegel und die Dauer, bei
  der Verarbeitung die Phase, eine Unterzeile und ein Laufband. Eine bezelte
  NSButton laesst sich nicht faerben (setBezelColor_ blieb wirkungslos, gemessen 0
  von 12.672 Pixeln).
- Historie nach Tagen gruppiert („Heute“, „Gestern“, „Fr., 27. Nov.“) und
  zweizeilig: die Uhrzeit allein sagt nach Mitternacht nichts mehr, und eine Zeile
  zeigte von einem Diktat kaum mehr als den Anfang.
- Die Zeile unter dem Zeiger hebt sich in Akzentfarbe hervor und zeigt „Kopieren“.
  Dafuer braucht es eine eigene View mit NSTrackingArea.
- Die Fusszeile sagt, was gerade laeuft: Bereit, Aufnahme (mit Mikrofon),
  Erkennung oder Bereinigung — und welche Modelle. Fehlen die Bedienungshilfen,
  ersetzt die Warnung den Text und ein Klick oeffnet die Systemeinstellungen.
- Gezeichnete Views sind fuer VoiceOver unsichtbar, deshalb melden Taste und Zeilen
  sich ausdruecklich als Knopf mit Beschriftung.
"""
import math
from collections import deque

import objc
from AppKit import (
    NSAccessibilityButtonRole,
    NSApp,
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSBezierPath,
    NSButton,
    NSColor,
    NSEventMaskLeftMouseUp,
    NSEventMaskRightMouseUp,
    NSEventModifierFlagControl,
    NSEventTypeRightMouseUp,
    NSFont,
    NSFontAttributeName,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSImage,
    NSKernAttributeName,
    NSLineBreakByTruncatingTail,
    NSLineBreakByWordWrapping,
    NSMakeRect,
    NSMaxYEdge,
    NSMutableParagraphStyle,
    NSNoBorder,
    NSParagraphStyleAttributeName,
    NSPopover,
    NSPopoverBehaviorTransient,
    NSScrollView,
    NSTrackingActiveInActiveApp,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
    NSView,
    NSViewController,
)
from Foundation import (
    NSAttributedString,
    NSObject,
    NSPointInRect,
    NSRunLoop,
    NSRunLoopCommonModes,
    NSTimer,
)

from voice_transcript.applog import log

# ─── Masse aus dem Entwurf ───
WIDTH = 340
PAD = 14
INNER = WIDTH - 2 * PAD

PRIMARY_Y = PAD
PRIMARY_H = 56
GEAR_W = 44
GEAR_GAP = 8
PRIMARY_W = INNER - GEAR_W - GEAR_GAP
RADIUS = 12

LIST_Y = PRIMARY_Y + PRIMARY_H + 12
LIST_H = 300                 # gut fuenf Zeilen sichtbar, der Rest scrollt
FOOTER_Y = LIST_Y + LIST_H + 8
FOOTER_H = 40
HEIGHT = FOOTER_Y + FOOTER_H

ROW_H = 52
HEADER_H = 26
ROW_INSET = 10
ROW_TIME_W = 34
ROW_GAP = 10
COPY_TEXT = "Kopieren"

LEVEL_BARS = 18
ANIM_FPS = 30

TINTED_STATES = ("recording",)
# Waehrend dieser Zustaende arbeitet die App und die Taste ist kein Klickziel.
WORKING_STATES = ("transcribing", "processing")
ANIMATED_STATES = TINTED_STATES + WORKING_STATES


# ─────────────────────────── Zeichenhilfen ───────────────────────────

def _font(size, weight=NSFontWeightMedium, mono=False):
    if mono:
        # Tabellenziffern: die Zeit springt nicht, wenn eine 1 zur 2 wird.
        return NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight)
    return NSFont.systemFontOfSize_weight_(size, weight)


def _attr(text, size, color, weight=NSFontWeightMedium, mono=False, kern=None,
          wrap=False):
    stil = NSMutableParagraphStyle.alloc().init()
    stil.setLineBreakMode_(NSLineBreakByWordWrapping if wrap else NSLineBreakByTruncatingTail)
    if wrap:
        stil.setLineSpacing_(1.5)
    attrs = {
        NSFontAttributeName: _font(size, weight, mono),
        NSForegroundColorAttributeName: color,
        NSParagraphStyleAttributeName: stil,
    }
    if kern:
        attrs[NSKernAttributeName] = kern
    return NSAttributedString.alloc().initWithString_attributes_(text, attrs)


def _draw_line(s, x, mitte, breite=None):
    """Einzeiliger Text, vertikal um `mitte` zentriert. Rueckgabe: Breite."""
    groesse = s.size()
    breite = groesse.width if breite is None else breite
    s.drawInRect_(NSMakeRect(x, mitte - groesse.height / 2, breite, groesse.height))
    return groesse.width


def _draw_two_lines(s, x, y, breite, hoehe):
    """Bis zu zwei Zeilen, die letzte mit Auslassung."""
    # 1 << 0: UsesLineFragmentOrigin, 1 << 5: TruncatesLastVisibleLine
    s.drawWithRect_options_context_(NSMakeRect(x, y, breite, hoehe), (1 << 0) | (1 << 5), None)


def _round_rect(x, y, w, h, r):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), r, r)


def _is_dark(appearance):
    if appearance is None:
        return False
    best = appearance.bestMatchFromAppearancesWithNames_(
        [NSAppearanceNameAqua, NSAppearanceNameDarkAqua])
    return best == NSAppearanceNameDarkAqua


def _subtle(view):
    """Ruhige Flaeche: im Hellen 5 % Schwarz, im Dunkeln 8 % Weiss.

    Zur Zeichenzeit aus der Darstellung der View bestimmt. Eine dynamische Farbe
    (colorWithName_dynamicProvider_) verlor gemessen ihre Transparenz und zeichnete
    im Dunkelmodus deckend weisse Bloecke.
    """
    if _is_dark(view.effectiveAppearance()):
        return NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.08)
    return NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.05)


WHITE = NSColor.whiteColor()


def _draw_mic(x, y, groesse, farbe):
    """Gefuelltes Mikrofon im 16er-Raster des Entwurfs."""
    k = groesse / 16
    farbe.set()
    _round_rect(x + 5 * k, y + 1 * k, 6 * k, 9 * k, 3 * k).fill()
    bogen = NSBezierPath.bezierPath()
    bogen.moveToPoint_((x + 3 * k, y + 7.5 * k))
    bogen.curveToPoint_controlPoint1_controlPoint2_(
        (x + 13 * k, y + 7.5 * k), (x + 3 * k, y + 14 * k), (x + 13 * k, y + 14 * k))
    bogen.moveToPoint_((x + 8 * k, y + 12.5 * k))
    bogen.lineToPoint_((x + 8 * k, y + 15 * k))
    bogen.setLineWidth_(1.5 * k)
    bogen.setLineCapStyle_(1)
    bogen.stroke()


def _draw_waveform(x, mitte, farbe, phase=None):
    hoehen = (4, 10, 14, 8)
    for i, hb in enumerate(hoehen):
        alpha = 1.0
        if phase is not None:
            p = ((phase * 1000 - i * 150) % 1200) / 1200
            alpha = 0.35 + 0.65 * max(0.0, 1 - abs(p - 0.4) / 0.4)
        farbe.colorWithAlphaComponent_(alpha).set()
        _round_rect(x + 1 + i * 4, mitte - hb / 2, 2, hb, 1).fill()


def _draw_copy_icon(x, y, farbe):
    farbe.set()
    vorn = _round_rect(x + 3.5, y + 3.5, 7, 7.5, 1.6)
    vorn.setLineWidth_(1.2)
    vorn.stroke()
    hinten = NSBezierPath.bezierPath()
    hinten.moveToPoint_((x + 2, y + 8))
    hinten.lineToPoint_((x + 2, y + 2.6))
    hinten.curveToPoint_controlPoint1_controlPoint2_((x + 3.1, y + 1.5), (x + 2, y + 2), (x + 2.5, y + 1.5))
    hinten.lineToPoint_((x + 7.5, y + 1.5))
    hinten.setLineWidth_(1.2)
    hinten.setLineCapStyle_(1)
    hinten.stroke()


def _draw_book(x, y, farbe):
    """Aufgeschlagenes Buch, 12 x 12, wie im Entwurf."""
    farbe.set()
    for aussen in (1.5, 10.5):
        seite = NSBezierPath.bezierPath()
        seite.moveToPoint_((x + aussen, y + 2.2))
        seite.curveToPoint_controlPoint1_controlPoint2_(
            (x + 6, y + 2.6), (x + aussen + (1.6 if aussen < 6 else -1.6), y + 1.6),
            (x + aussen + (3.1 if aussen < 6 else -3.1), y + 1.7))
        seite.lineToPoint_((x + 6, y + 10.6))
        seite.curveToPoint_controlPoint1_controlPoint2_(
            (x + aussen, y + 10.2), (x + 6 + (-1.4 if aussen < 6 else 1.4), y + 9.7),
            (x + aussen + (1.4 if aussen < 6 else -1.4), y + 9.6))
        seite.closePath()
        seite.setLineWidth_(1.1)
        seite.setLineJoinStyle_(1)
        seite.stroke()


class _Flipped(NSView):
    """View mit Ursprung oben links — ein Panel liest man von oben nach unten."""

    def isFlipped(self):
        return True


# ─────────────────────────── Diktier-Taste ───────────────────────────

class _Primary(NSView):
    """Diktier-Taste und Zustandsanzeige in einem, selbst gezeichnet.

    Ruhe        Akzentfarbe, Mikrofon, „Diktieren“, Hotkey als Tastenkappen
    Aufnahme    Systemrot, Stopp-Quadrat, Live-Pegel, laufende Dauer
    Arbeit      ruhig gefuellt, Phase + Unterzeile, Dauer, Laufband; kein Klickziel
    """

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def hitTest_(self, punkt):
        # Die ganze Flaeche ist die Taste. Punkt in Koordinaten des Superviews.
        return self if NSPointInRect(punkt, self.frame()) else None

    def mouseDown_(self, _event):
        # Muss da sein: ohne beansprucht die View das Ereignis nicht, und mouseUp_
        # kommt nie an (gemessen: 0 Ausloesungen bei echtem Klick).
        pass

    def mouseUp_(self, _event):
        if self.state in WORKING_STATES:
            return
        if self.on_click is not None:
            self.on_click()

    # VoiceOver: eine gezeichnete View ist sonst stumm.
    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return NSAccessibilityButtonRole

    def accessibilityLabel(self):
        return self.titel

    def accessibilityPerformPress(self):
        self.mouseUp_(None)
        return True

    def drawRect_(self, _rect):
        try:
            self._zeichnen()
        except Exception as e:
            log(f"Panel: Taste nicht zeichenbar: {type(e).__name__}: {e}")

    @objc.python_method
    def _zeichnen(self):
        w, h = self.bounds().size.width, self.bounds().size.height
        mitte = h / 2
        state = self.state

        if state in TINTED_STATES:
            NSColor.systemRedColor().set()
        elif state in WORKING_STATES:
            _subtle(self).set()
        else:
            NSColor.controlAccentColor().set()
        _round_rect(0, 0, w, h, RADIUS).fill()

        x = 14
        if state in TINTED_STATES:
            WHITE.set()
            _round_rect(x, mitte - 6, 12, 12, 3).fill()
            x += 12 + 10
            x += _draw_line(_attr(self.titel, 15, WHITE, NSFontWeightSemibold), x, mitte) + 10
            zeit = _attr(self.detail or "", 14, WHITE, mono=True)
            zeit_w = zeit.size().width
            _draw_line(zeit, w - 14 - zeit_w, mitte)
            # Pegel mittig im freien Raum zwischen Titel und Zeit.
            frei_von, frei_bis = x, w - 14 - zeit_w - 10
            balken_w = LEVEL_BARS * 3 + (LEVEL_BARS - 1) * 2
            start = frei_von + max(0, (frei_bis - frei_von - balken_w) / 2)
            WHITE.set()
            for i, pegel in enumerate(self.pegel):
                hb = max(3, 22 * pegel)
                bx = start + i * 5
                if bx + 3 > frei_bis:
                    break
                _round_rect(bx, mitte - hb / 2, 3, hb, 1.5).fill()
            return

        if state in WORKING_STATES:
            label = NSColor.labelColor()
            _draw_waveform(x, mitte, label, self.phase if state == "transcribing" else None)
            x += 18 + 10
            zeit = _attr(self.detail or "", 14, NSColor.secondaryLabelColor(), mono=True)
            zeit_w = zeit.size().width
            _draw_line(zeit, w - 14 - zeit_w, mitte)
            text_w = w - 14 - zeit_w - 10 - x
            titel = _attr(self.titel, 15, label, NSFontWeightSemibold)
            if self.untertitel:
                unter = _attr(self.untertitel, 11, NSColor.secondaryLabelColor(), NSFontWeightRegular)
                th, uh = titel.size().height, unter.size().height
                oben = mitte - (th + uh) / 2
                titel.drawInRect_(NSMakeRect(x, oben, text_w, th))
                unter.drawInRect_(NSMakeRect(x, oben + th, text_w, uh))
            else:
                _draw_line(titel, x, mitte, text_w)
            # Laufband am unteren Rand: sagt „es laeuft“, nicht „so weit“.
            spur_w = w * 0.3
            pos = -spur_w + ((self.phase % 1.5) / 1.5) * (w + spur_w)
            von, bis = max(RADIUS / 2, pos), min(w - RADIUS / 2, pos + spur_w)
            if bis > von:
                NSColor.controlAccentColor().set()
                _round_rect(von, h - 3, bis - von, 3, 1.5).fill()
            return

        # Ruhe
        _draw_mic(x, mitte - 9, 18, WHITE)
        x += 18 + 10
        _draw_line(_attr(self.titel, 15, WHITE, NSFontWeightSemibold), x, mitte)
        kappen = [z for z in (self.detail or "") if not z.isspace()]
        kx = w - 14
        for zeichen in reversed(kappen):
            glyph = _attr(zeichen, 11, WHITE)
            kw = max(20, glyph.size().width + 8)
            kx -= kw
            WHITE.colorWithAlphaComponent_(0.22).set()
            _round_rect(kx, mitte - 10, kw, 20, 5).fill()
            _draw_line(glyph, kx + (kw - glyph.size().width) / 2, mitte)
            kx -= 3

    @objc.python_method
    def apply(self, state, titel, detail, untertitel=""):
        self.state = state
        self.titel = titel
        self.detail = detail
        self.untertitel = untertitel
        self.setNeedsDisplay_(True)

    @objc.python_method
    def tick(self, pegel, phase):
        """Ein Animationsschritt: Pegel anhaengen, Laufband weiterschieben."""
        self.phase = phase
        if self.state in TINTED_STATES:
            if pegel is None:
                pegel = 0.25 + 0.12 * math.sin(phase * 3.0)
            alt = self.pegel[-1] if self.pegel else 0.0
            faktor = 0.6 if pegel > alt else 0.25
            self.pegel.append(alt + (pegel - alt) * faktor)
        self.setNeedsDisplay_(True)


def make_primary(on_click):
    view = _Primary.alloc().initWithFrame_(NSMakeRect(PAD, PRIMARY_Y, PRIMARY_W, PRIMARY_H))
    view.state = "idle"
    view.titel = ""
    view.detail = ""
    view.untertitel = ""
    view.phase = 0.0
    view.pegel = deque([0.0] * LEVEL_BARS, maxlen=LEVEL_BARS)
    view.on_click = on_click
    return view


class _Tile(NSView):
    """Ruhige, abgerundete Flaeche hinter dem Zahnrad."""

    def drawRect_(self, _rect):
        _subtle(self).set()
        b = self.bounds()
        _round_rect(0, 0, b.size.width, b.size.height, RADIUS).fill()


# ─────────────────────────── Historie ───────────────────────────

class _Header(NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        s = _attr(self.text.upper(), 11, NSColor.secondaryLabelColor(), NSFontWeightSemibold, kern=0.5)
        hoehe = s.size().height
        s.drawInRect_(NSMakeRect(ROW_INSET, self.bounds().size.height - hoehe - 4, INNER, hoehe))


class _Row(NSView):
    """Eine Historienzeile, die auf den Zeiger reagiert."""

    def isFlipped(self):
        return True

    def isOpaque(self):
        return False

    def acceptsFirstMouse_(self, _event):
        # Im Popover soll der erste Klick schon kopieren und nicht bloss aktivieren.
        return True

    def mouseDown_(self, _event):
        pass

    def mouseUp_(self, _event):
        if self.on_click is not None:
            self.on_click(self.index)

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return NSAccessibilityButtonRole

    def accessibilityLabel(self):
        return f"Diktat von {self.zeit} kopieren: {self.text}"

    def accessibilityPerformPress(self):
        self.mouseUp_(None)
        return True

    def updateTrackingAreas(self):
        # Bei jeder Groessenaenderung neu setzen, sonst zeigt der Bereich ins Leere.
        for bereich in self.trackingAreas():
            self.removeTrackingArea_(bereich)
        self.addTrackingArea_(
            NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(),
                NSTrackingMouseEnteredAndExited | NSTrackingActiveInActiveApp
                | NSTrackingInVisibleRect,
                self, None,
            )
        )

    def mouseEntered_(self, _event):
        self.hover = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, _event):
        self.hover = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, _rect):
        try:
            self._zeichnen()
        except Exception as e:
            log(f"Panel: Zeile nicht zeichenbar: {type(e).__name__}: {e}")

    @objc.python_method
    def _zeichnen(self):
        w, h = self.bounds().size.width, self.bounds().size.height
        if self.hover:
            NSColor.selectedContentBackgroundColor().set()
            _round_rect(0, 0, w, h, 8).fill()
            text_farbe = NSColor.alternateSelectedControlTextColor()
            zeit_farbe = text_farbe.colorWithAlphaComponent_(0.8)
        else:
            text_farbe = NSColor.labelColor()
            zeit_farbe = NSColor.secondaryLabelColor()

        oben = 8
        zeit = _attr(self.zeit, 11, zeit_farbe, mono=True)
        zeit.drawInRect_(NSMakeRect(ROW_INSET, oben + 1.5, ROW_TIME_W, zeit.size().height))

        text_x = ROW_INSET + ROW_TIME_W + ROW_GAP
        text_w = w - text_x - ROW_INSET
        if self.hover:
            # Platz fuer „Kopieren“ nur unter dem Zeiger: dauerhaft kostete er jede
            # Zeile rund 20 Zeichen.
            knopf = _attr(COPY_TEXT, 11, text_farbe)
            kw = 8 + 12 + 5 + knopf.size().width + 8
            kx = w - ROW_INSET - kw
            ky = (h - 24) / 2
            text_farbe.colorWithAlphaComponent_(0.2).set()
            _round_rect(kx, ky, kw, 24, 6).fill()
            _draw_copy_icon(kx + 8, ky + 6, text_farbe)
            _draw_line(knopf, kx + 8 + 12 + 5, ky + 12)
            text_w = kx - 8 - text_x
        _draw_two_lines(_attr(self.text, 13, text_farbe, NSFontWeightRegular, wrap=True),
                        text_x, oben, text_w, h - 2 * oben + 2)


def make_row(index, eintrag, y, on_click):
    """Modulfunktion, weil PyObjC jede Methode einer ObjC-Subklasse als Selektor
    deutet und eine Fabrik mit Argumenten zu keinem passt."""
    row = _Row.alloc().initWithFrame_(NSMakeRect(0, y, INNER, ROW_H))
    row.hover = False
    row.index = index
    row.zeit = eintrag["time"]
    row.text = eintrag["label"]
    row.on_click = on_click
    # Den Tracking-Bereich selbst setzen: gemessen hatte die Zeile sonst auch im
    # Fenster noch null Bereiche, und der Hover blieb aus.
    row.updateTrackingAreas()
    return row


def make_header(text, y):
    header = _Header.alloc().initWithFrame_(NSMakeRect(0, y, INNER, HEADER_H))
    header.text = text
    return header


def group_by_day(eintraege):
    """[(tag, [(index, eintrag), …]), …] in der Reihenfolge der Eintraege."""
    gruppen = []
    for index, eintrag in enumerate(eintraege):
        tag = eintrag.get("day") or ""
        if not gruppen or gruppen[-1][0] != tag:
            gruppen.append((tag, []))
        gruppen[-1][1].append((index, eintrag))
    return gruppen


# ─────────────────────────── Fusszeile ───────────────────────────

TONE_COLORS = {
    "ok": NSColor.systemGreenColor,
    "warn": NSColor.systemOrangeColor,
    "rec": NSColor.systemRedColor,
    "busy": NSColor.controlAccentColor,
}


class _Footer(NSView):
    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, _event):
        pass

    def mouseUp_(self, event):
        # Der Glossar-Knopf rechts hat Vorrang; der Rest der Zeile loest die
        # Aktion des Zustands aus (Bedienungshilfen oeffnen).
        rect = getattr(self, "glossar_rect", None)
        if rect is not None and event is not None:
            punkt = self.convertPoint_fromView_(event.locationInWindow(), None)
            if NSPointInRect(punkt, rect):
                if self.on_glossary is not None:
                    self.on_glossary()
                return
        if self.status.get("action") and self.on_action is not None:
            self.on_action(self.status["action"])

    def drawRect_(self, _rect):
        try:
            self._zeichnen()
        except Exception as e:
            log(f"Panel: Fusszeile nicht zeichenbar: {type(e).__name__}: {e}")

    @objc.python_method
    def _zeichnen(self):
        w, h = self.bounds().size.width, self.bounds().size.height
        NSColor.separatorColor().set()
        NSBezierPath.fillRect_(NSMakeRect(4, 0, w - 8, 1))
        mitte = (h + 1) / 2

        ton = self.status.get("tone") or ("warn" if self.status.get("warn") else "ok")
        TONE_COLORS.get(ton, NSColor.systemGreenColor)().set()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(6, mitte - 3.5, 7, 7)).fill()

        # Rechts der Einstieg ins Glossar: Buch und Anzahl. In Ruhe ausgeschrieben,
        # waehrend eines Diktats nur die Zahl — der Zustand braucht dann den Platz.
        rx = w - 4
        self.glossar_rect = None
        anzahl = self.status.get("glossary")
        farbe = (NSColor.systemOrangeColor() if ton == "warn"
                 else NSColor.secondaryLabelColor())
        text = _attr(self.status.get("text", ""), 12, farbe)
        chips = self.status.get("chips") or []
        leise = _attr(" · " + " · ".join(chips), 12, NSColor.tertiaryLabelColor()) if chips else None
        if anzahl is not None:
            # Ausgeschrieben nur, wenn links trotzdem alles ganz passt — eine
            # abgeschnittene Warnung waere schlimmer als ein knapper Knopf.
            lang = _attr(f"{anzahl} Begriffe", 11, NSColor.labelColor())
            links = text.size().width + (leise.size().width if leise else 0)
            passt = 21 + links + 8 + (8 + 12 + 5 + lang.size().width + 8) <= w - 4
            s = lang if passt else _attr(str(anzahl), 11, NSColor.labelColor())
            cw = 8 + 12 + 5 + s.size().width + 8
            rx -= cw
            self.glossar_rect = NSMakeRect(rx, mitte - 11, cw, 22)
            _subtle(self).set()
            _round_rect(rx, mitte - 11, cw, 22, 6).fill()
            _draw_book(rx + 8, mitte - 6, NSColor.labelColor())
            _draw_line(s, rx + 8 + 12 + 5, mitte)
            rx -= 8

        # Links der Zustand, die Modelle gedaempft dahinter — nur, wenn sie ganz passen.
        x = 21
        frei = max(0, rx - x)
        breite = min(text.size().width, frei)
        _draw_line(text, x, mitte, breite)
        if leise is not None and breite + leise.size().width <= frei:
            _draw_line(leise, x + breite, mitte, frei - breite)


# ─────────────────────────── Panel-Inhalt ───────────────────────────

class PanelController(NSViewController):
    """Inhalt des Popovers. Instanzieren ueber make_controller()."""

    @objc.python_method
    def _build(self):
        root = _Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))

        self.primary = make_primary(self._primaer_geklickt)
        root.addSubview_(self.primary)

        kachel = _Tile.alloc().initWithFrame_(
            NSMakeRect(PAD + PRIMARY_W + GEAR_GAP, PRIMARY_Y, GEAR_W, PRIMARY_H))
        root.addSubview_(kachel)
        self.gear_button = NSButton.buttonWithTitle_target_action_("", self, "gearClicked:")
        self.gear_button.setFrame_(kachel.frame())
        self.gear_button.setBordered_(False)
        symbol = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "gearshape", "Einstellungen")
        if symbol is not None:
            self.gear_button.setImage_(symbol)
        else:
            self.gear_button.setTitle_("⚙")
        self.gear_button.setToolTip_("Einstellungen")
        root.addSubview_(self.gear_button)

        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, LIST_Y, INNER, LIST_H))
        self.scroll.setBorderType_(NSNoBorder)
        self.scroll.setDrawsBackground_(False)
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.rows = _Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, INNER, LIST_H))
        self.scroll.setDocumentView_(self.rows)
        root.addSubview_(self.scroll)

        self.footer = _Footer.alloc().initWithFrame_(NSMakeRect(PAD, FOOTER_Y, INNER, FOOTER_H - 6))
        self.footer.status = {}
        self.footer.glossar_rect = None
        self.footer.on_action = self._status_aktion
        self.footer.on_glossary = self._glossar_geklickt
        root.addSubview_(self.footer)

        self.setView_(root)

    # ─── Aktualisieren ───

    @objc.python_method
    def refresh(self):
        """Alles neu — beim Oeffnen des Panels."""
        self.refresh_status()
        self.refresh_history()

    @objc.python_method
    def refresh_status(self):
        """Taste und Fusszeile. Billig, darf im Sekundentakt laufen.

        Bewusst ohne die Historie: deren Neuaufbau setzt die Scroll-Position zurueck.
        """
        d = self.delegate
        state = d.panel_state()
        status = d.panel_status()

        if state in ANIMATED_STATES:
            detail = d.panel_elapsed() or ""
        else:
            detail = d.panel_hotkey_label()
        self.primary.apply(state, d.panel_dictate_label(), detail, d.panel_subtitle())

        self.footer.status = status
        self.footer.setNeedsDisplay_(True)

    @objc.python_method
    def refresh_history(self):
        for view in self._row_views:
            view.removeFromSuperview()
        self._row_views = []
        self._history = self.delegate.panel_history()

        if not self._history:
            self.rows.setFrameSize_((INNER, LIST_H))
            leer = make_header("Noch keine Diktate", 0)
            self.rows.addSubview_(leer)
            self._row_views.append(leer)
            return

        y = 0
        teile = []
        for tag, eintraege in group_by_day(self._history):
            if tag:
                teile.append(make_header(tag, y))
                y += HEADER_H
            for index, eintrag in eintraege:
                teile.append(make_row(index, eintrag, y, self._history_geklickt))
                y += ROW_H
            y += 4
        # Dokument-View mitwachsen lassen, sonst scrollt die Liste nicht.
        self.rows.setFrameSize_((INNER, max(y, LIST_H)))
        for view in teile:
            self.rows.addSubview_(view)
            self._row_views.append(view)

    @objc.python_method
    def animate(self, pegel, phase):
        self.primary.tick(pegel, phase)

    # ─── Aktionen ───

    @objc.python_method
    def _history_geklickt(self, index):
        if 0 <= index < len(self._history):
            self.delegate.panel_copy(self._history[index]["text"])

    @objc.python_method
    def _primaer_geklickt(self):
        self.delegate.panel_toggle_dictation()

    @objc.python_method
    def _glossar_geklickt(self):
        self.delegate.panel_open_glossary()

    @objc.python_method
    def _status_aktion(self, aktion):
        self.delegate.panel_status_action(aktion)

    def gearClicked_(self, _sender):
        self.delegate.panel_open_settings()

    def animTick_(self, _timer):
        try:
            self.owner._anim_tick()
        except Exception as e:
            log(f"Panel: Animation fehlgeschlagen: {type(e).__name__}: {e}")


def make_controller(delegate):
    """Baut den Panel-Inhalt.

    Modulfunktion statt Klassenmethode: PyObjC deutet jede Methode einer
    ObjC-Subklasse als Selektor (BadPrototypeError beim Import).
    initWithNibName_bundle_(None, None) statt init(): sonst sucht der Controller ein
    Nib. Die View entsteht gleich hier — ein spaetes loadView() lieferte 0x0.
    """
    controller = PanelController.alloc().initWithNibName_bundle_(None, None)
    controller.delegate = delegate
    controller.owner = None
    controller._history = []
    controller._row_views = []
    controller._build()
    return controller


# ─────────────────────────── Statusitem-Anbindung ───────────────────────────

class ClickRouter(NSObject):
    """Leitet Klicks auf das Statusitem an Python weiter (target/action braucht
    ein ObjC-Objekt, rumps.App ist keins)."""

    def clicked_(self, _sender):
        event = NSApp.currentEvent()
        right = event is not None and (
            event.type() == NSEventTypeRightMouseUp
            or bool(event.modifierFlags() & NSEventModifierFlagControl)
        )
        self.on_click(right)


def make_router(on_click):
    router = ClickRouter.alloc().init()
    router.on_click = on_click
    return router


def attach(status_item, on_click):
    """Klemmt das Menue ab und laesst Klicks stattdessen an on_click gehen.

    Solange ein Menue am Statusitem haengt, oeffnet der Linksklick immer dieses
    Menue. Der Rechtsklick haengt es kurz zurueck (siehe menubar._show_menu).
    Rueckgabe: (button, router) — der Router muss am Leben bleiben.
    """
    button = status_item.button()
    if button is None:
        raise RuntimeError("Statusitem hat keine button() — Popover nicht moeglich")

    router = make_router(on_click)
    status_item.setMenu_(None)
    button.setTarget_(router)
    button.setAction_("clicked:")
    button.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)
    return button, router


class Panel:
    """Haelt Popover und Controller und regelt das Auf und Zu."""

    def __init__(self, delegate, button):
        import time

        self._time = time
        self._t0 = time.monotonic()
        self._anim_timer = None
        self.delegate = delegate
        self.button = button
        self.controller = make_controller(delegate)
        self.controller.owner = self
        self.popover = NSPopover.alloc().init()
        self.popover.setContentViewController_(self.controller)
        self.popover.setContentSize_((WIDTH, HEIGHT))
        # Transient: ein Klick daneben schliesst das Panel, wie beim Menue.
        self.popover.setBehavior_(NSPopoverBehaviorTransient)

    @property
    def is_open(self):
        return bool(self.popover.isShown())

    def show(self):
        """Oeffnet das Panel. Rueckgabe: True, wenn es tatsaechlich sichtbar ist —
        sonst weicht der Aufrufer aufs Menue aus (bei schlafendem Display etwa
        bleibt isShown() False, ohne dass ein Fehler kommt)."""
        try:
            self.controller.refresh()
            # Als LSUIElement muss die App sich aktivieren, sonst schliesst sich das
            # Popover teils sofort wieder.
            NSApp.activateIgnoringOtherApps_(True)
            self.popover.showRelativeToRect_ofView_preferredEdge_(
                self.button.bounds(), self.button, NSMaxYEdge)
        except Exception as e:
            log(f"Panel liess sich nicht oeffnen: {type(e).__name__}: {e}")
            return False
        self._sync_animation()
        return self.is_open

    def close(self):
        self._stop_animation()
        self.popover.performClose_(None)

    def toggle(self):
        if self.is_open:
            self.close()
            return True
        return self.show()

    # ─── Animation (Pegel, Laufband) — nur bei offenem Panel ───

    def _sync_animation(self):
        soll = self.is_open and self.delegate.panel_state() in ANIMATED_STATES
        if soll and self._anim_timer is None:
            self._anim_timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0 / ANIM_FPS, self.controller, "animTick:", None, True)
            NSRunLoop.mainRunLoop().addTimer_forMode_(self._anim_timer, NSRunLoopCommonModes)
        elif not soll:
            self._stop_animation()

    def _stop_animation(self):
        if self._anim_timer is not None:
            self._anim_timer.invalidate()
            self._anim_timer = None

    def _anim_tick(self):
        if not self.is_open:
            self._stop_animation()
            return
        phase = self._time.monotonic() - self._t0
        self.controller.animate(self.delegate.panel_level(), phase)

    def _if_open(self, what, fn):
        if not self.is_open:
            return
        try:
            fn()
        except Exception as e:
            log(f"Panel-Aktualisierung ({what}) fehlgeschlagen: {type(e).__name__}: {e}")

    def refresh_status_if_open(self):
        """Taste und Fusszeile nachziehen — billig, laeuft im Sekundentakt."""
        self._if_open("Status", self.controller.refresh_status)
        self._if_open("Animation", self._sync_animation)

    def refresh_history_if_open(self):
        """Liste neu aufbauen — setzt die Scroll-Position zurueck, also nur nach
        einer Aenderung der Historie."""
        self._if_open("Historie", self.controller.refresh_history)
