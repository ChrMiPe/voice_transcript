"""Fenster „Fachbegriffe": das Glossar sichtbar und bearbeitbar.

Entwurf: Claude Design, Canvas „Voice Transcript Design", Zeichenfläche
„Fachbegriffe". Bis hierher gab es nur einen Textdialog hinter
„Einstellungen → Fachbegriffe verwalten…" — eine Liste ohne Kategorien, ohne
Suche und ohne Hinweis darauf, welche Begriffe Whisper ueberhaupt erreichen.

- Links die Kategorien, rechts ihre Begriffe. Die Suche geht ueber alle.
- Der Stern schickt einen Begriff zuerst an Whisper. Whisper liest nur ~700
  Zeichen; welche Begriffe ankommen, zeigt „im Hinweis" und die Leiste unten.
- „kurz": unter 6 Buchstaben kein Lautabgleich (siehe glossary.py), der Begriff
  wirkt dann nur im Hinweis und in der Bereinigung.
- Jede Aenderung wird sofort gespeichert und wirkt beim naechsten Diktat.
- Loeschen geht mit einem Klick, deshalb ist es mit ⌘Z rueckgaengig zu machen.
"""
import objc
from AppKit import (
    NSApp,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSButton,
    NSColor,
    NSFont,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSImage,
    NSImageSymbolConfiguration,
    NSLineBreakByTruncatingTail,
    NSLineBreakByWordWrapping,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSNoBorder,
    NSScrollView,
    NSSearchField,
    NSTableColumn,
    NSTableView,
    NSTextField,
    NSTextFieldRoundedBezel,
    NSView,
    NSViewHeightSizable,
    NSViewMaxYMargin,
    NSViewMinXMargin,
    NSViewMinYMargin,
    NSViewWidthSizable,
    NSVisualEffectView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled,
)
from Foundation import NSIndexSet, NSObject

from voice_transcript import glossary
from voice_transcript.applog import log
from voice_transcript.config import GLOSSARY_MIN_CHARS, WHISPER_PROMPT_MAX_CHARS

WIDTH, HEIGHT = 800, 680
SIDEBAR_W = 210
FOOTER_H = 64
ROW_H = 32
ALLE = "Alle"

_VE_SIDEBAR = 7          # NSVisualEffectMaterialSidebar
_VE_BEHIND_WINDOW = 0


def _is_short(term):
    return len(glossary._normalisieren(term)) < GLOSSARY_MIN_CHARS


def _label(text, size, weight=NSFontWeightRegular, color=None, frame=None, wrap=False):
    feld = NSTextField.labelWithString_(text)
    feld.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    feld.setTextColor_(color or NSColor.labelColor())
    if wrap:
        feld.setLineBreakMode_(NSLineBreakByWordWrapping)
        feld.setUsesSingleLineMode_(False)
        feld.cell().setWraps_(True)
    else:
        feld.setLineBreakMode_(NSLineBreakByTruncatingTail)
    if frame is not None:
        feld.setFrame_(frame)
    return feld


def _symbol(name, size=13, weight=NSFontWeightRegular):
    bild = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if bild is None:
        return None
    konfig = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, weight)
    return bild.imageWithSymbolConfiguration_(konfig)


def ensure_edit_menu():
    """Unsichtbares Bearbeiten-Menue, damit ⌘X/C/V/A/Z in Textfeldern gehen.

    Eine App, die nur in der Menueleiste lebt (LSUIElement), hat kein Hauptmenue —
    und ohne Menue-Eintrag laufen auch die Standard-Kuerzel ins Leere. Das Menue
    bleibt unsichtbar; es geht nur um die Tastenkuerzel.
    """
    haupt = NSApp.mainMenu()
    if haupt is None:
        haupt = NSMenu.alloc().initWithTitle_("Hauptmenü")
        NSApp.setMainMenu_(haupt)
    if haupt.itemWithTitle_("Bearbeiten") is not None:
        return
    menue = NSMenu.alloc().initWithTitle_("Bearbeiten")
    for titel, aktion, taste in (
        ("Widerrufen", "undo:", "z"), ("Wiederholen", "redo:", "Z"), (None, None, None),
        ("Ausschneiden", "cut:", "x"), ("Kopieren", "copy:", "c"),
        ("Einsetzen", "paste:", "v"), ("Alles auswählen", "selectAll:", "a"),
    ):
        if titel is None:
            menue.addItem_(NSMenuItem.separatorItem())
        else:
            menue.addItemWithTitle_action_keyEquivalent_(titel, aktion, taste)
    eintrag = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Bearbeiten", None, "")
    eintrag.setSubmenu_(menue)
    haupt.addItem_(eintrag)


class _GlossarFlipped(NSView):
    def isFlipped(self):
        return True


class _GlossarLine(NSView):
    def drawRect_(self, _rect):
        NSColor.separatorColor().set()
        NSBezierPath.fillRect_(self.bounds())


class _GlossarMeter(NSView):
    """Wie voll der Whisper-Hinweis ist.

    Voll ist der Normalfall — das Auffuellen nutzt den Platz. Orange heisst nur:
    markierte Begriffe passen nicht mehr alle hinein.
    """

    def drawRect_(self, _rect):
        b = self.bounds()
        NSColor.quaternaryLabelColor().set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 2, 2).fill()
        anteil = max(0.0, min(1.0, getattr(self, "anteil", 0.0)))
        (NSColor.systemOrangeColor() if getattr(self, "warnung", False)
         else NSColor.controlAccentColor()).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, b.size.width * anteil, b.size.height), 2, 2).fill()


class GlossaryController(NSObject):
    """Fenster, beide Tabellen und das Speichern. Anlegen ueber make_glossary_window()."""

    # ─── Aufbau ───

    @objc.python_method
    def _build(self):
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH, HEIGHT),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable,
            NSBackingStoreBuffered, False,
        )
        self.window.setTitle_("Fachbegriffe")
        self.window.setReleasedWhenClosed_(False)
        self.window.setMinSize_((640, 460))
        self.window.center()

        root = _GlossarFlipped.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))
        self.window.setContentView_(root)
        body_h = HEIGHT - FOOTER_H

        # Seitenleiste
        seite = _GlossarFlipped.alloc().initWithFrame_(NSMakeRect(0, 0, SIDEBAR_W, body_h))
        seite.setAutoresizingMask_(NSViewHeightSizable)
        effekt = NSVisualEffectView.alloc().initWithFrame_(seite.bounds())
        effekt.setMaterial_(_VE_SIDEBAR)
        effekt.setBlendingMode_(_VE_BEHIND_WINDOW)
        effekt.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        seite.addSubview_(effekt)
        seite.addSubview_(_label("KATEGORIEN", 11, NSFontWeightSemibold,
                                 NSColor.secondaryLabelColor(), NSMakeRect(18, 14, 170, 16)))
        self.cat_table, cat_scroll = self._table(NSMakeRect(8, 36, SIDEBAR_W - 16, body_h - 36 - 44), 28)
        self._source_list(self.cat_table)
        seite.addSubview_(cat_scroll)
        plus = NSButton.buttonWithTitle_target_action_("+ Kategorie", self, "addCategory:")
        plus.setBordered_(False)
        plus.setFrame_(NSMakeRect(10, body_h - 38, 120, 28))
        plus.setAutoresizingMask_(NSViewMinYMargin)
        plus.setContentTintColor_(NSColor.secondaryLabelColor())
        seite.addSubview_(plus)
        root.addSubview_(seite)
        rand = _GlossarLine.alloc().initWithFrame_(NSMakeRect(SIDEBAR_W, 0, 1, body_h))
        rand.setAutoresizingMask_(NSViewHeightSizable)
        root.addSubview_(rand)

        # Hauptbereich
        main_w = WIDTH - SIDEBAR_W - 1
        haupt = _GlossarFlipped.alloc().initWithFrame_(NSMakeRect(SIDEBAR_W + 1, 0, main_w, body_h))
        haupt.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        self.title_label = _label("", 17, NSFontWeightSemibold, frame=NSMakeRect(18, 14, 300, 24))
        haupt.addSubview_(self.title_label)
        self.count_label = _label("", 12, color=NSColor.secondaryLabelColor(),
                                  frame=NSMakeRect(18, 19, 120, 16))
        haupt.addSubview_(self.count_label)
        self.search = NSSearchField.alloc().initWithFrame_(NSMakeRect(main_w - 218, 14, 200, 24))
        self.search.setPlaceholderString_("Suchen")
        self.search.setTarget_(self)
        self.search.setAction_("searchChanged:")
        self.search.setAutoresizingMask_(NSViewMinXMargin)
        haupt.addSubview_(self.search)
        self.add_field = NSTextField.alloc().initWithFrame_(NSMakeRect(18, 52, main_w - 36, 28))
        self.add_field.setBezelStyle_(NSTextFieldRoundedBezel)
        self.add_field.setTarget_(self)
        self.add_field.setAction_("addTerm:")
        self.add_field.setAutoresizingMask_(NSViewWidthSizable)
        haupt.addSubview_(self.add_field)
        self.term_table, term_scroll = self._table(
            NSMakeRect(10, 92, main_w - 20, body_h - 92 - 6), ROW_H)
        term_scroll.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        haupt.addSubview_(term_scroll)
        root.addSubview_(haupt)

        # Fusszeile
        fuss = _GlossarFlipped.alloc().initWithFrame_(NSMakeRect(0, body_h, WIDTH, FOOTER_H))
        fuss.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        linie = _GlossarLine.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, 1))
        linie.setAutoresizingMask_(NSViewWidthSizable)
        fuss.addSubview_(linie)
        self.hint_label = _label("", 12, NSFontWeightMedium, frame=NSMakeRect(16, 10, 240, 16))
        fuss.addSubview_(self.hint_label)
        self.meter = _GlossarMeter.alloc().initWithFrame_(NSMakeRect(16, 30, 230, 4))
        fuss.addSubview_(self.meter)
        self.chars_label = _label("", 11, color=NSColor.secondaryLabelColor(),
                                  frame=NSMakeRect(16, 38, 240, 14))
        fuss.addSubview_(self.chars_label)
        erklaerung = _label(
            "★ geht zuerst an Whisper, der Rest reihum aus allen Kategorien. Alle Begriffe "
            "wirken im Lautabgleich und in der Bereinigung.",
            11, color=NSColor.secondaryLabelColor(),
            frame=NSMakeRect(270, 12, WIDTH - 286, 40), wrap=True)
        erklaerung.setAutoresizingMask_(NSViewWidthSizable)
        fuss.addSubview_(erklaerung)
        root.addSubview_(fuss)

        # Erst jetzt verbinden: eine Tabelle fragt sofort nach ihren Zeilen, und vor
        # der Zuweisung oben gab es self.cat_table noch nicht.
        for tabelle in (self.cat_table, self.term_table):
            tabelle.setDataSource_(self)
            tabelle.setDelegate_(self)

    @objc.python_method
    def _table(self, frame, row_h):
        scroll = NSScrollView.alloc().initWithFrame_(frame)
        scroll.setBorderType_(NSNoBorder)
        scroll.setDrawsBackground_(False)
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setAutoresizingMask_(NSViewHeightSizable)
        table = NSTableView.alloc().initWithFrame_(scroll.bounds())
        spalte = NSTableColumn.alloc().initWithIdentifier_("c")
        spalte.setWidth_(frame.size.width - 4)
        spalte.setResizingMask_(1)  # NSTableColumnAutoresizingMask
        table.addTableColumn_(spalte)
        table.setHeaderView_(None)
        table.setRowHeight_(row_h)
        table.setBackgroundColor_(NSColor.clearColor())
        table.setColumnAutoresizingStyle_(1)  # Uniform
        scroll.setDocumentView_(table)
        return table, scroll

    @objc.python_method
    def _source_list(self, table):
        if hasattr(table, "setStyle_"):
            table.setStyle_(4)  # NSTableViewStyleSourceList
        table.setSelectionHighlightStyle_(1)  # SourceList

    # ─── Daten ───

    @objc.python_method
    def show(self):
        self.data = glossary.load_glossary()
        if not any(k["name"] == glossary.DEFAULT_CATEGORY for k in self.data["kategorien"]):
            self.data["kategorien"].append({"name": glossary.DEFAULT_CATEGORY, "begriffe": []})
        ensure_edit_menu()
        self._reload(keep_selection=False)
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(self.add_field)

    @objc.python_method
    def _categories(self):
        return [ALLE] + [k["name"] for k in self.data["kategorien"]]

    @objc.python_method
    def _category(self, name):
        return next((k for k in self.data["kategorien"] if k["name"] == name), None)

    @objc.python_method
    def _rows(self):
        """(begriff, kategorie) fuer die rechte Liste — gefiltert nach Kategorie bzw. Suche."""
        frage = str(self.search.stringValue() or "").strip().lower()
        zeilen = []
        for k in self.data["kategorien"]:
            if frage or self.kat == ALLE or self.kat == k["name"]:
                zeilen += [(t, k["name"]) for t in k["begriffe"]]
        if frage:
            zeilen = [z for z in zeilen if frage in z[0].lower()]
        return zeilen

    @objc.python_method
    def _reload(self, keep_selection=True):
        reihe = glossary.whisper_order(self.data)
        auswahl = glossary.whisper_selection(reihe)
        self._im_hinweis = set(auswahl)
        self._markiert = set(self.data["whisper"])
        zeichen = len(glossary.WHISPER_HEAD + ", ".join(auswahl) + glossary.WHISPER_TAIL) if auswahl else 0

        if self.kat not in self._categories():
            self.kat = ALLE
        self.rows = self._rows()
        gesamt = len(glossary.terms_of(self.data))

        self.window.setTitle_("Fachbegriffe")
        if hasattr(self.window, "setSubtitle_"):
            self.window.setSubtitle_(f"{gesamt} Begriffe · wirkt sofort")
        frage = str(self.search.stringValue() or "").strip()
        self.title_label.setStringValue_("Suche" if frage else self.kat)
        self.title_label.sizeToFit()
        rahmen = self.title_label.frame()
        self.count_label.setFrameOrigin_((rahmen.origin.x + rahmen.size.width + 8, 19))
        n = len(self.rows)
        self.count_label.setStringValue_(f"{n} Begriff" if n == 1 else f"{n} Begriffe")
        ziel = glossary.DEFAULT_CATEGORY if self.kat == ALLE else self.kat
        self.add_field.setPlaceholderString_(f"+  Neuen Begriff in „{ziel}“ eingeben, ↩ fügt hinzu")

        self.hint_label.setStringValue_(f"Whisper-Hinweis: {len(auswahl)} Begriffe")
        drin = len(self._markiert & self._im_hinweis)
        zu_viele = len(self._markiert) - drin
        if zu_viele > 0:
            self.chars_label.setStringValue_(
                f"{zu_viele} markierte passen nicht mehr hinein")
            self.chars_label.setTextColor_(NSColor.systemOrangeColor())
        else:
            self.chars_label.setStringValue_(f"{zeichen} von {WHISPER_PROMPT_MAX_CHARS} Zeichen")
            self.chars_label.setTextColor_(NSColor.secondaryLabelColor())
        self.meter.warnung = zu_viele > 0
        self.meter.anteil = zeichen / WHISPER_PROMPT_MAX_CHARS
        self.meter.setNeedsDisplay_(True)

        self.cat_table.reloadData()
        self.cat_table.selectRowIndexes_byExtendingSelection_(
            NSIndexSet.indexSetWithIndex_(self._categories().index(self.kat)), False)
        self.term_table.reloadData()

    @objc.python_method
    def _save(self):
        try:
            self.data = glossary.save_glossary(self.data)
        except OSError as e:
            log(f"Glossar nicht schreibbar: {e}")
            return
        if self.on_change is not None:
            self.on_change(len(glossary.terms_of(self.data)))
        self._reload()

    # ─── Tabellen ───

    def numberOfRowsInTableView_(self, table):
        if table is self.cat_table:
            return len(self._categories())
        return len(self.rows)

    def tableView_viewForTableColumn_row_(self, table, _column, row):
        breite = table.bounds().size.width
        if table is self.cat_table:
            return self._cat_view(row, breite)
        return self._term_view(row, breite)

    def tableViewSelectionDidChange_(self, notification):
        if notification.object() is not self.cat_table:
            return
        zeile = self.cat_table.selectedRow()
        kategorien = self._categories()
        if 0 <= zeile < len(kategorien) and kategorien[zeile] != self.kat:
            self.kat = kategorien[zeile]
            self.search.setStringValue_("")
            self._reload()

    @objc.python_method
    def _cat_view(self, row, breite):
        name = self._categories()[row]
        anzahl = (len(glossary.terms_of(self.data)) if name == ALLE
                  else len(self._category(name)["begriffe"]))
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, breite, 28))
        # Die Seitenleiste rueckt ihre Zeilen ein; die Zahl bleibt deshalb ein Stueck
        # vom Rand weg, sonst wurde sie abgeschnitten („40" -> „4").
        view.addSubview_(_label(name, 13, frame=NSMakeRect(8, 5, breite - 70, 18)))
        zahl = _label(str(anzahl), 12, color=NSColor.secondaryLabelColor(),
                      frame=NSMakeRect(breite - 62, 6, 36, 16))
        zahl.setAlignment_(2)  # rechts
        zahl.setAutoresizingMask_(NSViewMinXMargin)
        view.addSubview_(zahl)
        if name != ALLE:
            menue = NSMenu.alloc().initWithTitle_("")
            umbenennen = menue.addItemWithTitle_action_keyEquivalent_("Umbenennen …", "renameCategory:", "")
            umbenennen.setTarget_(self)
            umbenennen.setRepresentedObject_(name)
            loeschen = menue.addItemWithTitle_action_keyEquivalent_("Löschen …", "deleteCategory:", "")
            loeschen.setTarget_(self)
            loeschen.setRepresentedObject_(name)
            view.setMenu_(menue)
        return view

    @objc.python_method
    def _term_view(self, row, breite):
        term, kat = self.rows[row]
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, breite, ROW_H))

        markiert = term in self._markiert
        stern = NSButton.buttonWithImage_target_action_(
            _symbol("star.fill" if markiert else "star", 13), self, "toggleStar:")
        stern.setBordered_(False)
        stern.setTag_(row)
        stern.setFrame_(NSMakeRect(6, 6, 22, 20))
        stern.setContentTintColor_(NSColor.systemOrangeColor() if markiert else NSColor.tertiaryLabelColor())
        stern.setToolTip_("Nicht mehr zuerst an Whisper" if markiert else "Zuerst an Whisper")
        view.addSubview_(stern)

        # Rechts von aussen nach innen: Loeschen, Kategorie, „kurz", „im Hinweis".
        x = breite - 26
        weg = NSButton.buttonWithImage_target_action_(_symbol("xmark.circle.fill", 13), self, "deleteTerm:")
        weg.setBordered_(False)
        weg.setTag_(row)
        weg.setFrame_(NSMakeRect(x, 6, 20, 20))
        weg.setContentTintColor_(NSColor.tertiaryLabelColor())
        weg.setToolTip_(f"„{term}“ entfernen (⌘Z holt ihn zurück)")
        weg.setAutoresizingMask_(NSViewMinXMargin)
        view.addSubview_(weg)

        hinweise = []
        if self.kat == ALLE or str(self.search.stringValue() or "").strip():
            hinweise.append((kat, NSColor.tertiaryLabelColor()))
        if _is_short(term):
            hinweise.append(("kurz", NSColor.secondaryLabelColor()))
        if term in self._im_hinweis and not markiert:
            hinweise.append(("im Hinweis", NSColor.tertiaryLabelColor()))
        for text, farbe in hinweise:
            feld = _label(text, 11, color=farbe)
            feld.sizeToFit()
            w = feld.frame().size.width
            x -= w + 10
            feld.setFrameOrigin_((x, 9))
            feld.setAutoresizingMask_(NSViewMinXMargin)
            if text == "kurz":
                feld.setToolTip_("Unter 6 Buchstaben: kein Lautabgleich, wirkt nur im "
                                 "Whisper-Hinweis und in der Bereinigung")
            view.addSubview_(feld)

        name = _label(term, 13, frame=NSMakeRect(36, 7, max(40, x - 46), 18))
        name.setAutoresizingMask_(NSViewWidthSizable)
        view.addSubview_(name)
        return view

    # ─── Aktionen ───

    def searchChanged_(self, _sender):
        self._reload()

    def addTerm_(self, _sender):
        term = str(self.add_field.stringValue() or "").strip()
        if not term:
            return
        vorhanden = {t.lower(): t for t in glossary.terms_of(self.data)}
        if term.lower() in vorhanden:
            # Nicht doppelt anlegen — den vorhandenen zeigen.
            self.search.setStringValue_(vorhanden[term.lower()])
            self.add_field.setStringValue_("")
            self._reload()
            return
        ziel = glossary.DEFAULT_CATEGORY if self.kat == ALLE else self.kat
        kat = self._category(ziel)
        if kat is None:
            kat = {"name": ziel, "begriffe": []}
            self.data["kategorien"].append(kat)
        kat["begriffe"].insert(0, term)
        self.add_field.setStringValue_("")
        self._save()

    def toggleStar_(self, sender):
        term = self.rows[sender.tag()][0]
        if term in self.data["whisper"]:
            self.data["whisper"].remove(term)
        else:
            self.data["whisper"].append(term)
        self._save()

    def deleteTerm_(self, sender):
        term, kat_name = self.rows[sender.tag()]
        kat = self._category(kat_name)
        index = kat["begriffe"].index(term)
        war_markiert = term in self.data["whisper"]
        kat["begriffe"].remove(term)
        if war_markiert:
            self.data["whisper"].remove(term)
        self._save()

        um = self.window.undoManager()
        if um is not None:
            def zurueck(_ziel):
                k = self._category(kat_name)
                if k is None:
                    k = {"name": kat_name, "begriffe": []}
                    self.data["kategorien"].append(k)
                if term.lower() not in {t.lower() for t in glossary.terms_of(self.data)}:
                    k["begriffe"].insert(min(index, len(k["begriffe"])), term)
                    if war_markiert:
                        self.data["whisper"].append(term)
                    self._save()

            um.registerUndoWithTarget_handler_(self, zurueck)
            um.setActionName_(f"„{term}“ entfernen")

    def addCategory_(self, _sender):
        name = self._ask("Neue Kategorie", "Name der Kategorie:", "")
        if not name or self._category(name) is not None or name == ALLE:
            return
        self.data["kategorien"].append({"name": name, "begriffe": []})
        self.kat = name
        self._save()

    def renameCategory_(self, sender):
        alt = str(sender.representedObject())
        neu = self._ask("Kategorie umbenennen", f"Neuer Name für „{alt}“:", alt)
        if not neu or neu == alt or self._category(neu) is not None or neu == ALLE:
            return
        self._category(alt)["name"] = neu
        if self.kat == alt:
            self.kat = neu
        self._save()

    def deleteCategory_(self, sender):
        from AppKit import NSAlert, NSAlertFirstButtonReturn

        name = str(sender.representedObject())
        kat = self._category(name)
        if kat is None:
            return
        if name == glossary.DEFAULT_CATEGORY and kat["begriffe"]:
            # Wohin sonst mit den Begriffen? „Eigene" ist das Auffangbecken.
            from AppKit import NSBeep
            NSBeep()
            return
        if kat["begriffe"]:
            frage = NSAlert.alloc().init()
            frage.setMessageText_(f"„{name}“ löschen?")
            frage.setInformativeText_(
                f"Die {len(kat['begriffe'])} Begriffe wandern nach „{glossary.DEFAULT_CATEGORY}“.")
            frage.addButtonWithTitle_("Löschen")
            frage.addButtonWithTitle_("Abbrechen")
            if frage.runModal() != NSAlertFirstButtonReturn:
                return
            eigene = self._category(glossary.DEFAULT_CATEGORY)
            if eigene is None:
                eigene = {"name": glossary.DEFAULT_CATEGORY, "begriffe": []}
                self.data["kategorien"].append(eigene)
            eigene["begriffe"] += kat["begriffe"]
        self.data["kategorien"].remove(kat)
        if self.kat == name:
            self.kat = ALLE
        self._save()

    @objc.python_method
    def _ask(self, titel, text, vorgabe):
        from AppKit import NSAlert, NSAlertFirstButtonReturn

        frage = NSAlert.alloc().init()
        frage.setMessageText_(titel)
        frage.setInformativeText_(text)
        frage.addButtonWithTitle_("OK")
        frage.addButtonWithTitle_("Abbrechen")
        feld = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 260, 24))
        feld.setStringValue_(vorgabe)
        frage.setAccessoryView_(feld)
        frage.window().setInitialFirstResponder_(feld)
        if frage.runModal() != NSAlertFirstButtonReturn:
            return None
        return str(feld.stringValue() or "").strip() or None


def make_glossary_window(on_change=None):
    """Baut das Fenster. on_change(anzahl) nach jedem Speichern (fuers Panel).

    Modulfunktion, weil PyObjC jede Methode einer ObjC-Subklasse als Selektor deutet.
    """
    controller = GlossaryController.alloc().init()
    controller.on_change = on_change
    controller.kat = glossary.DEFAULT_CATEGORY
    controller.data = glossary.load_glossary()
    controller.rows = []
    controller._im_hinweis = set()
    controller._markiert = set()
    controller._build()
    if controller.data["kategorien"]:
        controller.kat = controller.data["kategorien"][0]["name"]
    return controller
