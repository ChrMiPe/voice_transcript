# Plan: Menüleisten-Icon passt überall, Panel wie das Kontrollzentrum

**Datum:** 2026-12-17

## Ziel & Kontext

Auf dem 32″-OLED-Monitor (2K) wird das Menüleisten-Icon oben und unten abgeschnitten. Auf dem
MacBook und auf dem zweiten Monitor passt es. Ursache: Das SF-Symbol wird mit 15 pt gezeichnet
(`SYMBOL_POINT_SIZE`) und ist damit 19 pt hoch. Der Statusbutton skaliert Bilder nie
(`imageScaling` = 2, keine Skalierung) und schneidet ab, was nicht in die Leiste passt. Die Leiste
ist auf dem MacBook mit Notch 34 pt hoch, auf einem Monitor ohne Notch nur 24 pt. Ohne
Retina-Skalierung (1 Pixel je Punkt) bleibt dort kein Puffer.

Darüber hinaus soll sich die App in der Menüleiste wie ein Systemmenü verhalten. Das Icon soll
nicht mehr in der Breite springen und gedrückt erscheinen, solange das Panel offen ist. Es soll
einen Tooltip haben, und das Panel soll ohne Pfeil direkt unter der Leiste öffnen, ohne der App im
Vordergrund den Fokus zu nehmen.

## Umfang

- **In Scope:**
  - Icon in Systemgröße, auf allen Bildschirmen gleich, alle Zustände gleich groß
  - Sicherung: verkleinern statt abschneiden
  - Tooltip und VoiceOver-Text je Zustand
  - Panel als nicht aktivierendes Fenster unter der Leiste statt `NSPopover`
  - Icon hervorgehoben, solange Panel oder Menü offen sind
  - README nachziehen
- **Out of Scope:**
  - Position der Aufnahme-Pille bei mehreren Monitoren
  - Inhalt des Panels (Diktier-Taste, Historie, Fußzeile)
  - Wechsel weg von rumps
  - die PNG-Icons in `assets/` (bleiben Fallback)
  - Glossar-Fenster und rumps-Dialoge

## Getroffene Entscheidungen

- **Icon überall gleich groß, etwa 16 pt hoch.** So sieht es auf allen Bildschirmen gleich aus und
  passt zu WLAN, Akku & Co. Auf dem MacBook wird es dadurch etwas kleiner als heute. Verworfen:
  je Bildschirm automatisch verkleinern, weil das Icon dann je nach Bildschirm unterschiedlich
  groß wäre.
- **Alle Zustände auf einer gemeinsamen Leinwand.** Heute ist das Mikrofon 15 pt breit, die
  Wellenform und das Achtung-Icon sind 18 pt breit. Während der Verarbeitung rutschen dadurch alle
  Icons links daneben. Eine feste Bildgröße hält die Breite des Statusitems konstant.
- **Panel ohne Fokuswechsel** (`NSPanel` mit `NonactivatingPanel`, wie die Pille). Die App im
  Vordergrund bleibt aktiv, und „Diktieren“ aus dem Panel schreibt dorthin, wo der Cursor war.
  Verworfen: weiter mit `activateIgnoringOtherApps_` öffnen. Dann landet der Text nur dann richtig,
  wenn macOS den Fokus zurückgibt.
- **Position mittig unter dem Icon**, auf dem Bildschirm des Klicks, mit Abstand zum
  Bildschirmrand. Verworfen: rechtsbündig mit dem Icon.
- **Schließen** bei Klick daneben, Esc, erneutem Klick aufs Icon und wenn ein anderes Menü aufgeht.
- **Aussehen:** halbtransparent wie Systemmenüs, abgerundete Ecken, kurzer Fade beim Ein- und
  Ausblenden.
- **Tooltip ohne Hotkey**, z. B. „Voice Transcript · Bereit“. VoiceOver liest denselben Text.
  Verworfen: Tooltip mit Hotkey.
- **Prüfung:** pytest für Größe, Breite, Tooltip und Position. Was man nur am Bildschirm sieht,
  wird von Hand geprüft. Ein Prüfskript mit laufender App wurde bewusst nicht gewählt.

## Aufgelöste Abhängigkeiten & Annahmen

- Gemessen auf dem MacBook: Ein 13-pt-Symbol (Skala medium) ergibt `mic` und `mic.fill` mit
  14 × 16 pt und `waveform` mit 15 × 16 pt. Das ist dieselbe Größe wie ein Symbol ohne
  Konfiguration, also die Systemgröße. 15 pt ergibt 15 × 19 pt.
- `NSStatusBar.thickness()` meldet 22 pt. Das Statusfenster auf dem MacBook ist 34 pt hoch.
- rumps legt das Statusitem mit variabler Länge an (`statusItemWithLength_(-1)`) und setzt Bilder
  über das veraltete `NSStatusItem.setImage_`. Die App setzt Animationsbilder schon heute direkt
  über `button().setImage_`.
- Die Pille (`pill.py`) nutzt bereits `NSPanel` mit `NonactivatingPanel` und `NSVisualEffectView`.
  Das ist das Vorbild für das Panel.
- Die Hover-Zeilen im Panel registrieren ihre Tracking-Bereiche mit `NSTrackingActiveInActiveApp`
  (`panel.py`, `updateTrackingAreas`). Weil die App künftig nicht mehr aktiv wird, muss das
  `NSTrackingActiveAlways` werden, sonst bleibt der Hover aus.
- Die Tests importieren `menubar.py` schon heute samt aller Icon-Bilder (`test_ui_helpers.py`).
  Größenprüfungen per pytest sind also ohne laufende App möglich.
- Annahme: Der 32″-OLED läuft ohne Retina-Skalierung. Für die Lösung spielt das keine Rolle, weil
  16 pt in jede Leiste von 22 pt oder mehr passen.

## Gewählter Ansatz

**Icon (`menubar.py`):**
- `SYMBOL_POINT_SIZE` wird 13.
- Jedes Zustandsbild wird zentriert auf eine gemeinsame Leinwand gezeichnet: Ruhe, die
  Aufnahme-Puls-Bilder, die Wellenform-Bilder und das Achtung-Icon. Die Leinwand ist so breit wie
  das breiteste Bild (das Achtung-Icon mit Punkt) und höchstens 16 pt hoch.
- Dafür entsteht `NSImage.imageWithSize_flipped_drawingHandler_` mit fester Größe. Bilder ohne
  Farbe bleiben Template, damit macOS Hell und Dunkel übernimmt. Eingefärbte Bilder bleiben
  `template=False`.
- Nach dem Anlegen des Statusitems wird `button().setImageScaling_(NSImageScaleProportionallyDown)`
  gesetzt.
- `_apply_icon` setzt das Bild direkt am Button, sobald es ihn gibt.

**Tooltip:**
- Eine reine Funktion `status_tooltip(state, attention)` liefert den Text, z. B.:
  - „Voice Transcript · Bereit“
  - „Voice Transcript · Aufnahme läuft“
  - „Voice Transcript · Wird erkannt …“
  - „Voice Transcript · Wird bereinigt …“
  - „Voice Transcript · Bedienungshilfen fehlen“
  - „Voice Transcript · LLM nicht erreichbar“
- Der Text enthält keinen Hotkey.
- `_apply_state` und `_update_status` setzen `setToolTip_` und `setAccessibilityLabel_` am Button.

**Panel (`panel.py`):**
- `NSPopover` fällt weg. Neu ist eine `NSPanel`-Unterklasse mit:
  - `canBecomeKeyWindow` = True, `cancelOperation_` schließt
  - Stil borderless + `NonactivatingPanel`, Ebene über der Menüleiste
  - `collectionBehavior` CanJoinAllSpaces, FullScreenAuxiliary, Transient
  - klarem Hintergrund und Schatten
- Als Inhalt dient eine `NSVisualEffectView` (Material wie Menüs, BehindWindow) mit abgerundeten
  Ecken. Darin liegt die bestehende Controller-View.
- Eine reine Funktion `panel_frame(icon_rect, visible_frame, size, gap, margin)` berechnet die
  Position: mittig unter dem Icon, auf den sichtbaren Bereich des Bildschirms begrenzt. Den
  Bildschirm liefert das Fenster des Buttons.
- Öffnen: `orderFrontRegardless` + `makeKeyWindow` ohne `activateIgnoringOtherApps_`, dazu ein
  Fade über `NSAnimationContext`.
- Schließen über diese Wege:
  - `windowDidResignKey`
  - einen globalen Maus-Monitor (Klick in eine andere App oder ein anderes Menü)
  - Esc
  - Klick aufs Icon (Toggle wie heute)
- Die Tracking-Bereiche stehen auf `NSTrackingActiveAlways`.

**Hervorhebung:**
- `button.highlight_(True)` beim Öffnen des Panels und `False` beim Schließen.
- Ebenso um das Aufklappen des Einstellungs-Untermenüs am Zahnrad (`open_settings_menu`).
- Das Rechtsklick-Menü hebt macOS selbst hervor.

## Umsetzungsschritte

1. **Icon:** Symbolgröße 13 pt, gemeinsame Leinwand für alle Zustands- und Animationsbilder,
   Sicherung über `imageScaling`. Dazu `tests/test_menubar_icon.py` mit Tests für Höhe und
   gleiche Größe.
2. **Tooltip und VoiceOver:** `status_tooltip` schreiben, am Button setzen und in
   `tests/test_menubar_icon.py` testen.
3. **Panel:** `panel_frame` schreiben und in `tests/test_panel_frame.py` testen. Danach
   `NSPopover` durch das nicht aktivierende `NSPanel` ersetzen, mit allen Schließwegen und Fade.
   Die Tracking-Bereiche auf `NSTrackingActiveAlways` umstellen.
4. **Hervorhebung:** Icon gedrückt bei offenem Panel und beim Einstellungs-Untermenü.
5. **README:** den Abschnitt „Das Menüleisten-Icon“ anpassen (Größe, feste Breite, Tooltip).
   Außerdem den Abschnitt „Panel (Linksklick)“, die Verzeichnisübersicht und die Technik-Tabelle
   auf `NSPanel` statt Popover umstellen.

## Akzeptanzkriterien

- **A1** Jedes Icon-Bild ist höchstens 16 pt hoch: Ruhe, alle Aufnahme-Puls-Bilder, alle
  Wellenform-Bilder und das Achtung-Icon.
  Prüfung: `uv run --frozen pytest -q tests/test_menubar_icon.py::test_jedes_icon_hoechstens_16_pt` · Schritt 1
- **A2** Alle Icon-Bilder haben dieselbe Breite und Höhe. Das Statusitem springt beim
  Zustandswechsel nicht mehr.
  Prüfung: `uv run --frozen pytest -q tests/test_menubar_icon.py::test_alle_icons_gleich_gross` · Schritt 1
- **A3** Auf dem 32″-OLED ist das Icon in allen vier Zuständen vollständig zu sehen: Ruhe,
  Aufnahme, Verarbeitung und Achtung.
  Prüfung: manuell – OLED als Bildschirm aktivieren, ein Diktat durchlaufen lassen und für das
  Achtung-Icon die LLM-Bereinigung bei gestopptem Server beobachten · Schritt 1
- **A4** Tooltip und VoiceOver-Text nennen je Zustand „Voice Transcript · <Zustand>“, im
  Achtungsfall den Grund, und enthalten keinen Hotkey.
  Prüfung: `uv run --frozen pytest -q tests/test_menubar_icon.py::test_tooltip_je_zustand_ohne_hotkey` · Schritt 2
- **A5** Das Panel liegt mittig unter dem Icon und vollständig im sichtbaren Bereich des
  Bildschirms, auf dem das Icon geklickt wurde, auch auf einem zweiten Bildschirm und nahe am
  rechten Rand.
  Prüfung: `uv run --frozen pytest -q tests/test_panel_frame.py` · Schritt 3
- **A6** Das Panel öffnet ohne Pfeil direkt unter der Leiste, halbtransparent und mit Fade. Es
  schließt bei Klick daneben, bei Esc, bei erneutem Klick aufs Icon und wenn ein anderes Menü
  aufgeht.
  Prüfung: manuell – jeden der vier Wege einmal auf MacBook und OLED auslösen · Schritt 3
- **A7** Beim Öffnen des Panels bleibt die App im Vordergrund aktiv. „Diktieren“ aus dem Panel
  fügt den Text in TextEdit am Cursor ein.
  Prüfung: manuell – in TextEdit tippen, Panel öffnen, „Diktieren“ klicken, sprechen, stoppen
  und prüfen, dass der Text in TextEdit steht · Schritt 3
- **A8** Das Icon ist hervorgehoben, solange Panel oder Einstellungs-Untermenü offen sind, und
  danach wieder flach.
  Prüfung: manuell – Panel öffnen und schließen, Zahnrad öffnen und schließen · Schritt 4
- **A9** Die bestehenden Tests laufen weiter durch.
  Prüfung: `uv run --frozen pytest -q`
- **A10** Das README beschreibt das Panel als `NSPanel` und erwähnt kein Popover mehr.
  Prüfung: `! grep -qi popover README.md` · Schritt 5

## Offene Punkte

Keine.
