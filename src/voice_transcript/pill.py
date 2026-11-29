"""Aufnahme-Pille: schwebt unten mittig über allen Fenstern und nimmt keinen Fokus.

Entwurf: Claude Design, Canvas „Voice Transcript Design“, Zeichenfläche
„Aufnahme-Pille“. Dunkel in beiden Modi, wie ein System-HUD.

Warum ein eigenes Fenster: Waehrend des Diktats ist das Panel zu (der Fokus muss im
Zielfenster bleiben), und das Menueleisten-Icon sieht man nur aus dem Augenwinkel.
Die Pille zeigt, dass das Mikrofon hoert (Live-Pegel), wie lange schon, und wie das
Diktat ausging — und ersetzt damit die macOS-Mitteilungen „Starte Diktat…“ und
„Text eingefügt!“.

Technik:
- NSPanel mit NonactivatingPanel: ein Klick stoppt die Aufnahme, ohne die App zu
  aktivieren. Sonst landete der Text danach im falschen Fenster.
- Alles wird in einer View selbst gezeichnet (drawRect_). Ein Baum aus NSTextFields
  und Image-Views muesste fuer jeden Zustand umgebaut werden; so ist ein Zustand nur
  ein anderer Zweig im Zeichnen.
- Ein Timer laeuft nur, solange etwas animiert ist, und nur bei sichtbarer Pille.
"""
import math
import time
from collections import deque

from AppKit import (
    NSAnimationContext,
    NSAppearance,
    NSAppearanceNameDarkAqua,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSFontWeightMedium,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSMakeRect,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSAttributedString, NSRunLoop, NSRunLoopCommonModes, NSTimer

from voice_transcript.applog import log

# ─── Masse aus dem Entwurf ───
BOTTOM_OFFSET = 44          # Abstand zur Unterkante des sichtbaren Bereichs (ueber dem Dock)
HEIGHT_RECORDING = 48
HEIGHT_COMPACT = 44
PAD_LEFT = 16
PAD_RIGHT = 18
GAP = 12
BAR_COUNT = 28
BAR_W = 3
BAR_GAP = 2
BAR_MAX_H = 26
BAR_MIN_H = 3
DOT = 10
FPS = 30

# Wie lange ein Ausgang stehen bleibt, bevor die Pille ausblendet (Sekunden).
LINGER = {"done": 1.2, "clipboard": 4.0, "empty": 2.5, "error": 4.0}
ANIMATED = ("recording", "transcribing", "processing")
FADE = 0.18

_VE_MATERIAL_HUD = 13       # NSVisualEffectMaterialHUDWindow
_VE_BEHIND_WINDOW = 0       # NSVisualEffectBlendingModeBehindWindow
_VE_ACTIVE = 1              # NSVisualEffectStateActive


def format_done(words, seconds):
    """„42 Wörter · 4,6 s“ — deutsches Komma, Einzahl beachtet."""
    teile = []
    if words is not None:
        teile.append("1 Wort" if words == 1 else f"{words} Wörter")
    if seconds is not None:
        teile.append(f"{seconds:.1f} s".replace(".", ","))
    return " · ".join(teile)


def smooth_level(previous, new, attack=0.6, release=0.25):
    """Schnell hoch, langsam runter — so zappeln die Balken nicht bei jedem Rahmen."""
    faktor = attack if new > previous else release
    return previous + (new - previous) * faktor


def _rgba(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)


WHITE = NSColor.whiteColor()
RED = _rgba(255, 69, 58)
GREEN = _rgba(48, 209, 88)
ORANGE = _rgba(255, 159, 10)
FILL = _rgba(22, 22, 24, 0.55)      # ueber dem HUD-Material, damit es so dunkel wird wie im Entwurf
EDGE = _rgba(255, 255, 255, 0.14)


def _font(size, weight=NSFontWeightMedium, mono=False):
    if mono:
        return NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight)
    return NSFont.systemFontOfSize_weight_(size, weight)


def _text(s, size, alpha=0.92, weight=NSFontWeightMedium, mono=False):
    return NSAttributedString.alloc().initWithString_attributes_(s, {
        NSFontAttributeName: _font(size, weight, mono),
        NSForegroundColorAttributeName: WHITE.colorWithAlphaComponent_(alpha),
    })


def _round_rect(x, y, w, h, r):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), r, r)


class _PillView(NSView):
    """Zeichnet die Pille. Zustand und Daten setzt Pill (unten)."""

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, _event):
        # Muss da sein, sonst kommt mouseUp_ nicht an (siehe panel._Primary).
        pass

    def mouseUp_(self, _event):
        if self.state == "recording" and self.on_click is not None:
            self.on_click()

    def tick_(self, _timer):
        try:
            self.owner._tick()
        except Exception as e:
            log(f"Pille: Takt fehlgeschlagen: {type(e).__name__}: {e}")

    def hideLater_(self, _timer):
        self.owner._hide_timer = None
        self.owner.hide()

    def drawRect_(self, _rect):
        try:
            self.owner._draw(self.bounds())
        except Exception as e:
            log(f"Pille: Zeichnen fehlgeschlagen: {type(e).__name__}: {e}")


class Pill:
    """Die schwebende Anzeige. Alle Methoden auf dem Main-Thread aufrufen.

    level_provider: () -> 0..1 oder None (None: kein Pegel verfuegbar, etwa bei yap)
    elapsed_provider: () -> "0:12" oder None
    on_click: wird bei Klick waehrend der Aufnahme gerufen (stoppt sie)
    """

    def __init__(self, level_provider, elapsed_provider, on_click):
        self.level_provider = level_provider
        self.elapsed_provider = elapsed_provider
        self.state = None
        self.hint = ""
        self.title = ""
        self.detail = ""
        self._levels = deque([0.0] * BAR_COUNT, maxlen=BAR_COUNT)
        self._smoothed = 0.0
        self._t0 = time.monotonic()
        self._timer = None
        self._hide_timer = None
        self._visible = False

        rect = NSMakeRect(0, 0, 300, HEIGHT_RECORDING)
        self.window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False,
        )
        w = self.window
        w.setLevel_(NSStatusWindowLevel)
        w.setOpaque_(False)
        w.setBackgroundColor_(NSColor.clearColor())
        w.setHasShadow_(True)
        w.setHidesOnDeactivate_(False)
        w.setFloatingPanel_(True)
        w.setReleasedWhenClosed_(False)
        w.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        dunkel = NSAppearance.appearanceNamed_(NSAppearanceNameDarkAqua)
        if dunkel is not None:
            w.setAppearance_(dunkel)

        # Unscharfer Hintergrund wie beim System-HUD; die Kapselform ueber den Layer.
        self.effect = NSVisualEffectView.alloc().initWithFrame_(rect)
        self.effect.setMaterial_(_VE_MATERIAL_HUD)
        self.effect.setBlendingMode_(_VE_BEHIND_WINDOW)
        self.effect.setState_(_VE_ACTIVE)
        self.effect.setWantsLayer_(True)
        self.effect.layer().setMasksToBounds_(True)

        self.view = _PillView.alloc().initWithFrame_(rect)
        self.view.owner = self
        self.view.state = None
        self.view.on_click = on_click
        self.effect.addSubview_(self.view)
        w.setContentView_(self.effect)

    # ─── Oeffentlich ───

    def show(self, state, title="", detail="", hint=""):
        """Zeigt einen Zustand. Ausgaenge (done, clipboard, …) blenden selbst aus."""
        self._cancel_hide()
        if state == "recording" and self.state != "recording":
            self._levels = deque([0.0] * BAR_COUNT, maxlen=BAR_COUNT)
            self._smoothed = 0.0
        self.state = state
        self.view.state = state
        self.title, self.detail, self.hint = title, detail, hint
        self._layout()
        self.view.setNeedsDisplay_(True)
        self._fade_in()
        self._sync_timer()
        if state in LINGER:
            self._hide_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                LINGER[state], self.view, "hideLater:", None, False
            )

    def hide(self):
        self._cancel_hide()
        self.state = None
        self.view.state = None
        self._sync_timer()
        if not self._visible:
            return
        self._visible = False

        def fertig():
            if not self._visible:
                self.window.orderOut_(None)

        self._animate_alpha(0.0, fertig)

    # ─── Intern ───

    def _cancel_hide(self):
        if self._hide_timer is not None:
            self._hide_timer.invalidate()
            self._hide_timer = None

    def _fade_in(self):
        if self._visible:
            return
        self._visible = True
        self.window.setAlphaValue_(0.0)
        self.window.orderFrontRegardless()
        self._animate_alpha(1.0)

    def _animate_alpha(self, ziel, fertig=None):
        """Blendet auf `ziel`. Die Bloecke muessen None zurueckgeben — ein Lambda,
        das ein Tupel liefert, lehnt PyObjC ab („expecting void return value“),
        und die Pille erschien nie."""
        def gruppe(ctx):
            ctx.setDuration_(FADE)
            self.window.animator().setAlphaValue_(ziel)

        def danach():
            if fertig is not None:
                fertig()

        NSAnimationContext.runAnimationGroup_completionHandler_(gruppe, danach)

    def _sync_timer(self):
        soll = self.state in ANIMATED
        if soll and self._timer is None:
            self._timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0 / FPS, self.view, "tick:", None, True
            )
            # Common Modes: der Takt soll auch laufen, solange ein Menue offen ist.
            NSRunLoop.mainRunLoop().addTimer_forMode_(self._timer, NSRunLoopCommonModes)
        elif not soll and self._timer is not None:
            self._timer.invalidate()
            self._timer = None

    def _tick(self):
        if self.state == "recording":
            pegel = self.level_provider() if self.level_provider else None
            if pegel is None:
                # Kein echter Pegel (yap): ruhiges Atmen statt erfundener Ausschlaege.
                t = time.monotonic() - self._t0
                pegel = 0.25 + 0.12 * math.sin(t * 3.0)
            self._smoothed = smooth_level(self._smoothed, pegel)
            self._levels.append(self._smoothed)
        self.view.setNeedsDisplay_(True)

    def _elapsed(self):
        try:
            return (self.elapsed_provider() if self.elapsed_provider else None) or "0:00"
        except Exception:
            return "0:00"

    # Breite je Zustand: Inhalt von links nach rechts, mit GAP dazwischen.
    def _parts(self):
        s = self.state
        if s == "recording":
            teile = [DOT, BAR_COUNT * BAR_W + (BAR_COUNT - 1) * BAR_GAP,
                     _text("0:00", 14, mono=True).size().width]
            if self.hint:
                teile += [1, _text(self.hint, 12, 0.62).size().width]
            return teile
        if s in ("transcribing", "processing"):
            return [18, _text(self.title, 14).size().width,
                    _text("0:00", 13, 0.62, mono=True).size().width]
        teile = [20, _text(self.title, 14).size().width]
        if self.detail:
            breite = _text(self.detail, 13, 0.62).size().width
            if s == "clipboard":
                breite += _text("⌘V", 12).size().width + 12 + 4
            teile.append(breite)
        return teile

    def _layout(self):
        teile = self._parts()
        hoehe = HEIGHT_RECORDING if self.state == "recording" else HEIGHT_COMPACT
        gap = 14 if self.state == "recording" else GAP
        breite = math.ceil(PAD_LEFT + sum(teile) + gap * (len(teile) - 1) + PAD_RIGHT)

        screen = NSScreen.mainScreen() or (NSScreen.screens() or [None])[0]
        if screen is not None:
            sichtbar = screen.visibleFrame()
            x = sichtbar.origin.x + (sichtbar.size.width - breite) / 2
            y = sichtbar.origin.y + BOTTOM_OFFSET
        else:
            x, y = 0, BOTTOM_OFFSET
        self.window.setFrame_display_(NSMakeRect(x, y, breite, hoehe), True)
        self.effect.setFrame_(NSMakeRect(0, 0, breite, hoehe))
        self.effect.layer().setCornerRadius_(hoehe / 2)
        self.view.setFrame_(NSMakeRect(0, 0, breite, hoehe))
        self.window.invalidateShadow()

    # ─── Zeichnen ───

    def _draw(self, bounds):
        w, h = bounds.size.width, bounds.size.height
        FILL.set()
        _round_rect(0, 0, w, h, h / 2).fill()
        EDGE.set()
        rand = _round_rect(0.25, 0.25, w - 0.5, h - 0.5, h / 2)
        rand.setLineWidth_(0.5)
        rand.stroke()

        s = self.state
        mitte = h / 2
        x = PAD_LEFT
        t = time.monotonic() - self._t0

        if s == "recording":
            # Pulsierender Punkt: ein Ring waechst und verblasst (1,4 s).
            phase = (t % 1.4) / 1.4
            if phase < 0.7:
                ring = phase / 0.7
                RED.colorWithAlphaComponent_(0.55 * (1 - ring)).set()
                r = DOT / 2 + 7 * ring
                NSBezierPath.bezierPathWithOvalInRect_(
                    NSMakeRect(x + DOT / 2 - r, mitte - r, 2 * r, 2 * r)).fill()
            RED.set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x, mitte - DOT / 2, DOT, DOT)).fill()
            x += DOT + 14

            WHITE.colorWithAlphaComponent_(0.92).set()
            for i, pegel in enumerate(self._levels):
                # Leichte Formung zur Mitte, damit auch Stille nach Wellenform aussieht.
                hb = max(BAR_MIN_H, BAR_MAX_H * pegel)
                _round_rect(x + i * (BAR_W + BAR_GAP), mitte - hb / 2, BAR_W, hb, 1.5).fill()
            x += BAR_COUNT * BAR_W + (BAR_COUNT - 1) * BAR_GAP + 14

            zeit = _text(self._elapsed(), 14, mono=True)
            zeit.drawAtPoint_((x, mitte - zeit.size().height / 2))
            x += zeit.size().width + 14

            if self.hint:
                WHITE.colorWithAlphaComponent_(0.16).set()
                NSBezierPath.fillRect_(NSMakeRect(x, mitte - 9, 1, 18))
                x += 1 + 14
                hinweis = _text(self.hint, 12, 0.62)
                hinweis.drawAtPoint_((x, mitte - hinweis.size().height / 2))
            return

        if s in ("transcribing", "processing"):
            if s == "transcribing":
                self._draw_waveform(x, mitte, t)
            else:
                self._draw_pen(x, mitte)
            x += 18 + GAP
            titel = _text(self.title, 14)
            titel.drawAtPoint_((x, mitte - titel.size().height / 2))
            x += titel.size().width + GAP
            zeit = _text(self._elapsed(), 13, 0.62, mono=True)
            zeit.drawAtPoint_((x, mitte - zeit.size().height / 2))
            if s == "processing":
                # Laufband: sagt „es laeuft“, nicht „so weit“ — es gibt keine Quote.
                links, rechts = 22, w - 22
                spur = rechts - links
                breite = spur * 0.24
                pos = links - breite + ((t % 1.5) / 1.5) * (spur + breite)
                von, bis = max(links, pos), min(rechts, pos + breite)
                if bis > von:
                    WHITE.colorWithAlphaComponent_(0.75).set()
                    _round_rect(von, h - 7, bis - von, 2, 1).fill()
            return

        # Ausgaenge
        self._draw_outcome_icon(s, x, mitte)
        x += 20 + 10
        titel = _text(self.title, 14)
        titel.drawAtPoint_((x, mitte - titel.size().height / 2))
        x += titel.size().width + GAP
        if s == "clipboard":
            kappe = _text("⌘V", 12)
            kw = kappe.size().width + 12
            WHITE.colorWithAlphaComponent_(0.14).set()
            _round_rect(x, mitte - 10, kw, 20, 5).fill()
            kappe.drawAtPoint_((x + 6, mitte - kappe.size().height / 2))
            x += kw + 4
        if self.detail:
            detail = _text(self.detail, 13, 0.62)
            detail.drawAtPoint_((x, mitte - detail.size().height / 2))

    def _draw_waveform(self, x, mitte, t):
        # Variable Farbe: die Balken leuchten nacheinander auf (wie SF „variableColor“).
        hoehen = (4, 10, 14, 8)
        for i, hb in enumerate(hoehen):
            phase = ((t * 1000 - i * 150) % 1200) / 1200
            alpha = 0.3 + 0.7 * max(0.0, 1 - abs(phase - 0.4) / 0.4)
            WHITE.colorWithAlphaComponent_(alpha).set()
            _round_rect(x + 1 + i * 4, mitte - hb / 2, 2, hb, 1).fill()

    def _draw_pen(self, x, mitte):
        WHITE.set()
        oben = mitte - 8
        for dy, laenge in ((4, 12), (8, 8), (12, 5)):
            linie = NSBezierPath.bezierPath()
            linie.moveToPoint_((x + 2, oben + dy))
            linie.lineToPoint_((x + 2 + laenge, oben + dy))
            linie.setLineWidth_(1.5)
            linie.setLineCapStyle_(1)  # rund
            linie.stroke()
        stift = NSBezierPath.bezierPath()
        for i, (px, py) in enumerate(((10.5, 13.5), (11.7, 10.3), (14.3, 7.7), (15.7, 9.1), (13.1, 11.7))):
            punkt = (x + px, oben + py)
            stift.moveToPoint_(punkt) if i == 0 else stift.lineToPoint_(punkt)
        stift.closePath()
        stift.fill()

    def _draw_outcome_icon(self, s, x, mitte):
        oben = mitte - 10
        if s == "done":
            GREEN.set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 1, oben + 1, 18, 18)).fill()
            haken = NSBezierPath.bezierPath()
            haken.moveToPoint_((x + 6, oben + 10.4))
            haken.lineToPoint_((x + 8.6, oben + 13))
            haken.lineToPoint_((x + 14, oben + 7.6))
            haken.setLineWidth_(2)
            haken.setLineCapStyle_(1)
            haken.setLineJoinStyle_(1)
            WHITE.set()
            haken.stroke()
        elif s == "clipboard":
            ORANGE.set()
            _round_rect(x + 4, oben + 3.5, 12, 14, 2.5).fill()
            WHITE.set()
            _round_rect(x + 7, oben + 2, 6, 3.5, 1.2).fill()
            _rgba(28, 28, 30).set()
            for dy, laenge in ((10, 6), (13, 4)):
                NSBezierPath.fillRect_(NSMakeRect(x + 7, oben + dy - 0.7, laenge, 1.4))
        else:
            WHITE.colorWithAlphaComponent_(0.2).set()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 1, oben + 1, 18, 18)).fill()
            WHITE.set()
            _round_rect(x + 9, oben + 5.5, 2, 6.5, 1).fill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 8.8, oben + 13, 2.4, 2.4)).fill()
