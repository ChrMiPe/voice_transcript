# Voice Transcript

Diktier-App für die macOS-Menüleiste. Hotkey drücken, sprechen, Hotkey drücken — der bereinigte
Text landet am Cursor. Spracherkennung und Textbereinigung laufen **komplett lokal** auf dem Mac,
es verlässt kein Audio und kein Text das Gerät.

```
Hotkey ⌃⌘E → yap (Apple Speech) → Shortcuts → Füllwörter-Filter → LLM (Gemma 4 E4B) → Clipboard → ⌘V
```

Das lokale LLM korrigiert Grammatik, Interpunktion und Groß-/Kleinschreibung, macht aus
gesprochener Sprache Schriftsprache und setzt bei Themenwechseln Absätze — ohne den Inhalt zu
verändern.

## Features

- **Globaler Hotkey** zum Starten/Stoppen, Standard `⌃⌘E`, in der App änderbar
- **Lokales LLM** (Gemma 4 E4B via MLX) — offline, keine Cloud, keine API-Keys
- **Text-Shortcuts**: gesprochenes „chris email" wird zur echten Adresse
- **Menüleisten-Feedback**: Icon zeigt Ruhe / Aufnahme / Verarbeitung
- **Historie** der letzten 20 Diktate, per Klick zurück ins Clipboard
- **Graceful Degradation**: fällt das LLM aus, kommt der regex-bereinigte Text statt einer Fehlermeldung

## Voraussetzungen

| | |
|---|---|
| Hardware | Mac mit Apple Silicon (M1 oder neuer) — MLX läuft nicht auf Intel |
| System | macOS 13+ |
| Speicher | ~5,2 GB LLM + ~1,5 GB Whisper im Modell-Cache, ~360 MB Python-Dependencies |
| Tools | [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/), [yap](https://github.com/finnvoor/yap) — `install.sh` installiert fehlende automatisch |

> **Das Repo bleibt nach der Installation nötig.** Die `.app` enthält MLX absichtlich nicht
> (das Bundle wäre sonst mehrere GB groß), sie startet den LLM-Server per `uv run` aus dem Repo.
> Klone es also an einen dauerhaften Ort und lösche es nicht nach dem Build.

## Installation

### 1. Klonen und installieren

```bash
git clone git@github.com:ChrMiPe/voice_transcript.git ~/projects/voice_transcript
cd ~/projects/voice_transcript
bash install.sh
```

Das Script prüft die Hardware, installiert fehlende Tools (Homebrew, yap, uv), lädt die
Python-Dependencies und das LLM-Modell (~5,2 GB, nur beim ersten Mal), baut die `.app`, installiert
sie nach `/Applications`, signiert sie ad-hoc, richtet den Autostart als LaunchAgent ein und
startet die App.

Der Pfad ist frei wählbar — `install.sh` hinterlegt den Repo-Ort in
`~/Library/Application Support/VoiceTranscript/project_dir`, damit die gebaute App ihn findet.

### 2. Berechtigungen erteilen

macOS lässt Berechtigungen **nicht** per Script setzen — System Integrity Protection schützt die
TCC-Datenbank, jeder direkte `INSERT` scheitert lautlos.

| Bereich | Wofür | Symptom, wenn es fehlt | Wie |
|---------|-------|------------------------|-----|
| **Mikrofon** | Aufnahme durch `yap` | kein Text erkannt | fragt macOS beim ersten Diktat |
| **Spracherkennung** | Apples Speech-Framework | kein Text erkannt | fragt macOS beim ersten Diktat |
| **Bedienungshilfen** | Einfügen am Cursor via `⌘V` | „Text im Clipboard" statt Einfügen | Menü → `⚠ Bedienungshilfen fehlen` |

Der **Hotkey braucht keine Berechtigung**: er wird über Carbon `RegisterEventHotKey` beim
WindowServer registriert, nicht über einen Event-Monitor. Eingabeüberwachung ist damit hinfällig.

Einen **Dialog gibt es für Bedienungshilfen nicht mehr** — aktuelle macOS-Versionen lehnen das ab:

```
tccd: Service kTCCServiceAccessibility does not allow prompting; returning Unknown
tccd: Update Access Record: kTCCServiceAccessibility ... to Denied (System Set)
```

Der Aufruf ist trotzdem nötig, denn erst dieser `Denied`-Eintrag lässt die App in der Liste
erscheinen. Den Rest macht der Menüeintrag `⚠ Bedienungshilfen fehlen`: er öffnet den richtigen
Bereich, dort nur noch den Schalter umlegen.

> **Nach jedem Rebuild neu erteilen — und zwar richtig.** Ad-hoc signiert wechselt der cdhash bei
> jedem Build, und TCC bindet die Freigabe daran. Danach meldet die App „Bedienungshilfen fehlen",
> **obwohl der Schalter in den Systemeinstellungen an ist**:
>
> ```
> tccd: matchesCodeRequirement: … from com.voicetranscript.app
>       : cdhash H"d7541629…";  status: -67050        (errSecCSReqFailed)
> ```
>
> Gemessen: **den Schalter umzulegen ersetzt die gespeicherte Anforderung nicht**, und `tccutil reset
> Accessibility` ebenfalls nicht — derselbe cdhash vor und nach dem Reset. Es hilft nur, den Eintrag
> in der Liste zu **markieren und mit `−` zu entfernen**, dann mit `+` neu hinzuzufügen.
>
> Ein Designated Requirement auf die Bundle-ID (`codesign --requirements`) sieht wie die Lösung aus
> und ist keine: TCC prüft trotzdem einen cdhash. `codesign` setzt das Requirement zwar stabil — dass
> TCC es benutzt, ließ sich nicht zeigen. Und es wäre eine Aufweichung, denn mehrere Bundles können
> dieselbe ID tragen (auf dieser Maschine drei).
>
> Rebuild-fest wird es nur mit einem echten Zertifikat: `VOICE_TRANSCRIPT_SIGN_IDENTITY` setzen, dann
> lautet das Requirement `identifier "…" and certificate leaf = H"…"` und hängt am Schlüssel statt am
> Binary.

### 3. Shortcuts übernehmen (optional)

Die App startet ohne Shortcuts. Die Beispieldatei aus dem Repo aktivieren:

```bash
cp config/shortcuts.json ~/Library/Application\ Support/VoiceTranscript/
cp config/glossary.json  ~/Library/Application\ Support/VoiceTranscript/
```

Danach die App neu starten. Alternativ Shortcuts einzeln über das Menü anlegen.

### Manuelle Installation

<details>
<summary>Einzelschritte, falls du <code>install.sh</code> nicht ausführen willst</summary>

```bash
# 1. Tools
curl -LsSf https://astral.sh/uv/install.sh | sh
brew install yap

# 2. Dependencies
uv sync

# 3. LLM-Modell vorab laden (sonst passiert es beim ersten Start)
uv run python -c "from mlx_lm import load; load('mlx-community/gemma-4-e4b-it-4bit')"

# 4. App bauen, installieren, signieren, Repo-Pfad hinterlegen
bash build.sh
```

`install.sh` macht darüber hinaus nur noch den Autostart:

```bash
cp com.voicetranscript.app.plist ~/Library/LaunchAgents/
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.voicetranscript.app.plist
```

</details>

## Benutzung

1. **`⌃⌘E` drücken** — Ton („Tink"), das Icon wird rot und atmet, unten mittig erscheint die
   Aufnahme-Pille mit Live-Pegel
2. **Auf Deutsch sprechen**
3. **`⌃⌘E` erneut drücken** (oder auf die Pille klicken) — die Pille zeigt „Erkennt …" und
   „Bereinigt …", dann wird der Text am Cursor eingefügt (Ton „Purr", Pille „✓ Eingefügt")

**Scheitert das Einfügen, bleibt der Text im Clipboard** — dann reicht `⌘V`. Klappt es, wird deine
vorherige Zwischenablage wiederhergestellt: ein Diktat soll nicht verbrauchen, was du kopiert
hattest. Der Text bleibt in beiden Fällen über „Letzte Diktate" erreichbar.

Zwei Einschränkungen dabei, beide bewusst: `pbpaste` liefert nur Klartext, deshalb wird nur
nicht-leerer Text gesichert — ein Bild in der Zwischenablage bleibt unangetastet, statt durch
Nichts ersetzt zu werden. Und zwischen Einfügen und Wiederherstellen liegt eine kurze Wartezeit
(`PASTE_SETTLE_SECONDS`), weil `osascript` zurückkehrt, sobald das Tastenereignis abgeschickt ist —
die Ziel-App liest die Zwischenablage erst danach.

### Aufnahme-Pille

Während eines Diktats schwebt unten mittig eine dunkle Pille über allen Fenstern, wie ein
System-HUD. Entworfen in Claude Design (Canvas „Voice Transcript Design", Zeichenfläche
„Aufnahme-Pille"), gebaut in `pill.py`.

| Zustand | Anzeige |
|---|---|
| Aufnahme | roter, pulsierender Punkt · Live-Pegel vom Mikrofon · Dauer · „⌃⌘⇧E stoppt" |
| Erkennung | Wellenform, deren Balken nacheinander aufleuchten · „Erkennt …" · Dauer seit dem Stoppen |
| Bereinigung | „Bereinigt …" · Dauer · Laufband am unteren Rand |
| Eingefügt | grüner Haken · „42 Wörter · 4,6 s" — nach 1,2 s blendet sie aus |
| Nur im Clipboard | orange · „⌘V drücken" — bleibt 4 s |
| Nichts erkannt | mit Hinweis („Mikrofon stumm?", „Zu kurz") |

Die Pille **ersetzt die macOS-Mitteilungen** „Starte Diktat…" und „Text eingefügt!" — sie stehen
dort, wo man hinschaut, und verschwinden von selbst. Ohne Pille (Kommandozeile, Raycast) bleiben
die Mitteilungen.

- **`NSPanel` mit `NonactivatingPanel`:** ein Klick stoppt die Aufnahme, ohne die App zu aktivieren —
  sonst landete der Text danach im falschen Fenster.
- **Der Pegel ist echt:** `AVAudioRecorder` mit Metering, dBFS linear auf 0–1 (`recorder.level_from_db`,
  Untergrenze −55 dB), schnell hoch, langsam runter. Bei `yap` gibt es keinen Pegel, dann atmen die
  Balken ruhig, statt einen Ausschlag zu erfinden.
- **Ein Timer läuft nur, solange etwas animiert ist** (30 fps), und nie bei ausgeblendeter Pille.

### Panel (Linksklick)

Ein Linksklick auf das Icon öffnet das Panel, **340 × 430 pt**, entworfen in Claude Design
(Zeichenfläche „Panel"). Es geht wie das Kontrollzentrum ohne Pfeil direkt unter der Leiste auf,
mittig unter dem Icon und auf dem Bildschirm, auf dem geklickt wurde:

```
┌──────────────────────────────────────┐
│ ┌────────────────────────────┐ ┌──┐  │
│ │ 🎙 Diktieren   [⌃][⌘][⇧][E] │ │⚙ │  │  ← Hotkey als Tastenkappen
│ └────────────────────────────┘ └──┘  │
│  HEUTE                               │
│  15:41  Kannst du die Latenz beim    │  ← zweizeilig
│         Rollout nochmal prüfen …     │
│  15:12  Der Bilanzkreis für  [Kopieren]  ← unter dem Zeiger, weiß auf Akzent
│  GESTERN                             │
│  17:26  Für die Migration brauchen … │
│ ──────────────────────────────────── │
│  ● Bereit      [Whisper turbo][Gemma 4]  ← Fußzeile: Zustand + Modelle
└──────────────────────────────────────┘
```

| Element | Funktion |
|---------|----------|
| **Diktier-Taste** | Ruhe: Akzentfarbe, Hotkey als Tastenkappen. Aufnahme: rot, Live-Pegel, Dauer. Verarbeitung: ruhig, „Wird bereinigt …" mit Unterzeile („Erkannt in 1,5 s"), Laufband, kein Klickziel |
| **Historie** | die letzten 10, nach Tagen gruppiert („Heute", „Gestern", „Fr., 27. Nov."), zweizeilig. Die Zeile unter dem Zeiger zeigt `Kopieren`; Klick kopiert und schließt das Panel |
| **Fußzeile** | was gerade läuft: „Bereit", „Nimmt auf · MacBook Air-Mikrofon", „Erkennung mit …", „Bereinigung mit …" — rechts die Modelle. Fehlen die Bedienungshilfen, **ersetzt** die Warnung alles andere, ein Klick öffnet die Systemeinstellungen |

Taste, Zeilen und Fußzeile zeichnen sich selbst (`drawRect_`): eine bezelte `NSButton` lässt sich
nicht färben, und ein randloser `NSButton` hebt sich nicht hervor. Damit VoiceOver sie trotzdem
findet, melden Taste und Zeilen sich als Knopf mit Beschriftung. Die ruhigen Flächen (Zahnrad,
Chips) bestimmen Hell/Dunkel zur Zeichenzeit — eine dynamische `NSColor` verlor gemessen ihre
Transparenz und zeichnete im Dunkelmodus deckend weiße Blöcke.

Das Fenster ist ein eigenes `NSPanel` (`panel.make_panel_window`):

- **`NonactivatingPanel`:** Die App, in der man schreibt, bleibt vorn. „Diktieren“ aus dem Panel
  schreibt deshalb sicher dorthin, wo der Cursor war. Bis Dezember 2026 öffnete hier ein Fenster
  mit Pfeil, das `activateIgnoringOtherApps_` brauchte und der App dabei den Fokus nahm. In Ruhe
  wird das Panel Key, damit Esc ankommt. Während eines Diktats wird es nicht Key, sonst ginge das
  ⌘V zum Einfügen ans Panel. Startet ein Diktat per Hotkey, während das Panel offen ist, geht es
  zu.
- **Schließen** wie bei einem Menü: Klick daneben (Fokusverlust oder ein globaler Maus-Monitor,
  der auch Klicks in andere Menüleisten sieht), Esc, erneuter Klick aufs Icon.
- **Aussehen:** `NSVisualEffectView` mit dem Material der Systemmenüs, 16 pt Eckenradius, eine
  Haarlinie am Rand und 0,12 s Fade. Der Inhalt bekommt ausdrücklich die normale Hell- oder
  Dunkel-Darstellung. Unter der Effekt-View erbte er sonst die Vibrancy-Darstellung, und die
  Fußzeile stand dunkelgrau auf grau.
- **Hover** in der Historie über `NSTrackingActiveAlways`, weil die App nicht aktiv wird.
- Solange Panel oder Einstellungsmenü offen sind, ist das Icon gedrückt (`highlight_`).

### Menü (Rechtsklick)

Alles, was man selten braucht, bleibt im gewohnten `NSMenu`:

| Eintrag | Funktion |
|---------|----------|
| **Diktieren (⌃⌘E)** | wie die Taste im Panel |
| **Letzte Diktate** | Untermenü |
| **Einstellungen** | `Hotkey ändern…`, `Shortcuts verwalten…`, `Config-Ordner öffnen`, `Historie löschen…` |
| **Beenden (⌘Q)** | App und LLM-Server beenden |

Der Hotkey steht als Text im Titel, weil ein echtes Key-Equivalent am `NSMenuItem` bei offenem
Menü zusätzlich zum globalen Hotkey feuern und das Diktat doppelt starten würde. `⌘Q` bei
„Beenden" ist dagegen ein echtes Kürzel und wird von macOS rechtsbündig gesetzt.

Solange ein Menü am Statusitem hängt, fängt es jeden Linksklick ab und die Action der Taste feuert
nie — für das Panel muss es also abgeklemmt werden (`panel.attach`). Der Rechtsklick hängt es kurz
zurück, öffnet es und klemmt es wieder ab. Lässt sich das Panel nicht zeigen, fällt der Linksklick
automatisch auf das Menü zurück, damit der Klick nicht ins Leere geht.

Die Fußzeile im Panel und die Statuszeile im Menü zeigen, ob die LLM-Bereinigung tatsächlich
greift — ohne sie merkt man einen ausgefallenen Server nur daran, dass der Text schlechter aussieht:

| Panel | Menü | Bedeutung |
|-------|------|-----------|
| `Bereit` | `LLM bereit` | Server läuft, Socket erreichbar |
| `Bereit · Modelle entladen` | `LLM bereit — Modelle entladen` | Speicher freigegeben, lädt beim nächsten Diktat |
| `Lädt Modell …` | `LLM lädt Modell…` | Server gestartet, Modell noch nicht im RAM |
| `LLM nicht erreichbar` (orange) | `⚠ LLM nicht erreichbar` | nur der Füllwörter-Filter greift (siehe Troubleshooting) |
| `Bereit · Bereinigung aus` | `LLM-Bereinigung aus` | in den Einstellungen abgeschaltet |

### Das Menüleisten-Icon

SF Symbols statt mitgelieferter Bilder. Sie sind scharf in jeder Größe, Hell und Dunkel macht
macOS:

| Zustand | Symbol | Darstellung |
|---------|--------|-------------|
| Ruhe | `mic` | einfarbig, folgt der Menüleiste |
| Aufnahme | `mic.fill` | Systemrot, **atmet** zwischen voll und 50 % (1,4 s) |
| Verarbeitung | `waveform` | die Balken leuchten nacheinander auf (variable Farbe) |
| Achtung | `mic` + oranger Punkt | Bedienungshilfen fehlen oder LLM nicht erreichbar — nur in Ruhe |

Animiert wird mit 12 vorberechneten Bildern pro Sekunde, und nur in den bewegten Zuständen. Rot
funktioniert nur, weil ein eingefärbtes SF Symbol als `template=False` zurückkommt — bei
`template=True` verwirft macOS jede Farbe. Aus demselben Grund ist das Achtung-Icon gezeichnet: der
Handler malt das Mikrofon zur Zeichenzeit in `labelColor`, damit es trotz Farbe der Menüleiste
folgt. Die PNGs in `assets/` bleiben als Fallback, falls das System ein Symbol nicht kennt.

**Größe:** Die Symbole haben 13 pt (Skala medium), das ergibt Bilder von 16 pt Höhe. Das ist die
Systemgröße, also dieselbe wie bei einem Symbol ohne Konfiguration. Vorher waren es 15 pt und
19 pt Höhe, und auf einem Monitor ohne Retina (OLED mit 3440 × 1440, 1×) schnitt die Leiste
Kapsel und Fuß des Mikrofons ab. Der Statusbutton skaliert von Haus aus nicht, er schneidet ab.
Deshalb muss die Größe von vornherein passen, `NSImageScaleProportionallyDown` ist nur die
Sicherung.

**Feste Breite:** Alle Zustände liegen mittig auf derselben Leinwand (18 × 16 pt). Vorher war die
Wellenform 3 pt breiter als das Mikrofon, und bei jedem Wechsel in die Verarbeitung rutschten
alle Icons links daneben.

**Tooltip und VoiceOver:** Beide nennen den Zustand, z. B. „Voice Transcript · Bereit“, in Ruhe
mit dem Grund für den orangen Punkt („… · Bedienungshilfen fehlen“). Der Hotkey steht dort
bewusst nicht, er steht im Panel auf der Taste.

### Text-Shortcuts

Wörter, die nach der Spracherkennung ersetzt werden — praktisch für alles, was man nicht diktieren
mag. Vergleich ist case-insensitiv, längere Trigger gewinnen (`chris email privat` vor `chris email`).

| Trigger | Ersetzung |
|---------|-----------|
| `chris email` | `chris@example.com` |
| `meine adresse` | `Musterstraße 1, 12345 Berlin` |

## Konfiguration

Alles unter `~/Library/Application Support/VoiceTranscript/` (Menü → „Config-Ordner öffnen"):

| Datei | Inhalt |
|-------|--------|
| `shortcuts.json` | Text-Shortcuts (`{"trigger": "ersetzung"}`) |
| `glossary.json` | Fachbegriffe nach Kategorien plus ★-Liste — Whisper-Hinweis, phonetischer Abgleich und System-Prompt; bearbeitbar im Fenster „Fachbegriffe“ |
| `settings.json` | Hotkey, `asr_engine` (`whisper`/`yap`), `model_idle_timeout` (Sekunden, 0 = nie entladen), `keep_recordings` |
| `aufnahmen/` | nur mit „Aufnahmen für Modellvergleich behalten“: je Diktat `<zeit>.wav` + `<zeit>.roh.txt` — bleibt lokal, siehe `bench/` |
| `history.json` | letzte 20 Diktate (Rohtext + Ergebnis + Zeitstempel) |
| `project_dir` | Repo-Pfad, von `build.sh` geschrieben |
| `app.log` | Hotkey-Registrierung, `yap`-Fehler, abgelehntes Einfügen — die App hat als Bundle kein Terminal, hier landen die Details |

Modell, Temperatur und der System-Prompt für die Bereinigung stehen in
`src/voice_transcript/config.py`. `LLM_ENABLED = False` schaltet das LLM ab, dann bleibt nur der
Füllwörter-Filter. Nach Änderungen: `bash build.sh`.

Findet die App `uv` oder `yap` nicht, lassen sich die Pfade überschreiben:

| Variable | Zweck |
|----------|-------|
| `VOICE_TRANSCRIPT_UV` | Pfad zur `uv`-Binary |
| `VOICE_TRANSCRIPT_YAP` | Pfad zur `yap`-Binary |
| `VOICE_TRANSCRIPT_PROJECT_DIR` | Repo-Pfad (überschreibt `project_dir`) |

## Wie es funktioniert

Ein Diktat durchläuft fünf Stufen (`main.py: dictate()`):

1. **Aufnahme und Erkennung** — zwei Engines, umschaltbar (siehe „Spracherkennung"). Bei
   `whisper` nimmt `recorder.py` selbst auf und der LLM-Server transkribiert; bei `yap` nimmt Apple
   Speech selbst auf und wird per `SIGINT` gestoppt. Ob die in `/tmp/yap_dictation.pid` notierte PID
   noch lebt, wird geprüft — eine verwaiste Datei aus einem Absturz hätte sonst den nächsten
   Hotkey-Druck verschluckt.
2. **Fachbegriffe** — `glossary.py` zieht phonetisch passende Stellen auf die Begriffe aus
   `glossary.json` (siehe unten). Läuft *vor* den Shortcuts, damit eingesetzte Adressen und URLs
   nicht wieder verbogen werden.
3. **Shortcuts** — `shortcuts.py` ersetzt Trigger-Phrasen.
4. **Verzögerungslaute** — `cleanup.py` entfernt „ähm", „öhm", „hm". Nicht mehr: „also", „halt",
   „ja", „eigentlich", „eben", „quasi". Die trugen zu oft Bedeutung (siehe unten).
5. **LLM** — `llm.py` schickt den Text an den lokalen Server; das Ergebnis geht ins Clipboard und
   wird per AppleScript (`System Events`, `⌘V`) eingefügt.

**Der LLM-Server** (`llm_server.py`) hält das Modell dauerhaft im RAM und lauscht auf dem
Unix-Socket `/tmp/voice_transcript_llm.sock` — ohne ihn würde jedes Diktat mehrere Sekunden aufs
Modell-Laden warten. Die Menüleisten-App startet ihn beim Launch und beendet ihn beim Quit.

### Tempo

Gemessen auf einem M4 Air, vom Stoppen bis zum fertigen Text:

| | vorher | jetzt |
|---|---|---|
| erstes Diktat nach dem Entladen (25 s Audio) | 9–14 s | **~4 s** |
| nur die Bereinigung, 14 echte Diktate zusammen | 55,6 s | **31,6 s** |

Das Vorladen braucht 3–6 s und fällt in die Sprechzeit; wer kürzer spricht, wartet den Rest.

- **Vorladen beim Aufnahmestart** (`asr.warmup_async`, Server-Aktion `warmup`). Laut `app.log`
  entlädt der Server nach jeder Sitzung, fast jedes Diktat war damit ein Kaltstart — 1,2 s für
  Whisper und 3,3 s für Gemma, und zwar *nach* dem Stoppen.
- **Vorberechneter System-Prompt** (`LLMServer._prefix_cache`). System-Prompt und Glossar sind
  520 Tokens; deren Vorfüllen kostete bei jedem Diktat rund 1 s. Jetzt einmal, als KV-Cache, der
  pro Anfrage kopiert wird — neu berechnet nur nach einer Glossar-Änderung oder dem Entladen.
- **Prompt-Lookup-Dekodieren** (`lookup_decode`). Bereinigen heißt meist abschreiben — in 12 von
  20 Diktaten der Historie war die Ausgabe wortgleich. Der Server schlägt deshalb die nächsten
  4 Tokens direkt aus dem Diktat vor, und Gemma prüft sie in einem Rechenschritt; passt einer
  nicht, gilt ab dort Gemmas Vorhersage. Ohne Hilfsmodell, und gierig statt mit Temperatur.
  4 ist gemessen die beste Länge (k=8: 37,9 s, k=12: 40,6 s — längere Vorschläge scheitern öfter
  und kosten trotzdem Rechenzeit).

> **Warum spekulatives Dekodieren mit Gemma vorher scheiterte:** 20 der Schichten haben ein
> Gleitfenster von 512 Tokens, mlx-lm hält sie in einem `RotatingKVCache` — und der lässt sich
> nicht zurückspulen, sobald er übergelaufen ist. Mit 520 Tokens System-Prompt ist das vor dem
> ersten Wort der Fall. Ein unbegrenzter Cache, dessen Maske das Fenster durchsetzt
> (`WindowedKVCache`), rechnet dasselbe und lässt sich jederzeit kürzen. Gegenüber gieriger
> Einzelschritt-Dekodierung waren 10 von 14 Ausgaben identisch, die übrigen gleichwertig
> („irgendetwas" ↔ „etwas", ein Komma) — Rundungsunterschiede, weil mehrere Tokens auf einmal
> gerechnet werden.

**Alle MLX-Arbeit läuft auf einem Thread** (`LLMServer._auf_mlx`). MLX bindet Arrays an den
Stream des Threads, in dem sie entstehen; der Server bedient aber jede Verbindung in einem eigenen
Thread. Solange ein Modell im selben Thread geladen und benutzt wurde, fiel das nicht auf — mit dem
Vorladen nicht mehr: „There is no Stream(gpu, 1) in current thread", und die App wich still auf
yap und den Einzelprozess aus, der Gemma bei jedem Diktat neu lädt.

Dazu kleinere Dinge: Mitteilungen werden nicht mehr abgewartet (je ~0,1 s, eine davon lag *vor* dem
Aufnahmestart), und die Zwischenablage wird erst nach der Rückmeldung wiederhergestellt.

Der Textbereinigung ist bewusst misstraut. Drei Fälle führen dazu, dass der unbereinigte Text
gewinnt — jeder mit Benachrichtigung und Eintrag in `app.log`:

| Fall | Erkennung |
|------|-----------|
| **Ausgabe abgeschnitten** | `finish_reason == "length"` aus `stream_generate` |
| **Ausgabe leer** | nach dem Entfernen der `<think>`-Blöcke bleibt nichts |
| **Ausgabe zu kurz** | unter `MIN_LENGTH_RATIO` (30 %) der Eingabe → zusammengefasst statt bereinigt |

Das Token-Budget richtet sich nach der Eingabe (`TOKEN_BUDGET_FACTOR` × Eingabe-Tokens +
`TOKEN_BUDGET_MARGIN`, gedeckelt auf `MLX_MAX_TOKENS`), denn Bereinigen heißt nicht erfinden: die
Ausgabe ist ungefähr so lang wie das Diktat.

> Vorher stand hier ein fester Deckel von 1024 Tokens. Bei 4,10 Zeichen pro Token — mit dem
> damaligen Qwen-Tokenizer gemessen — sind das nur ~4.200 Zeichen Ausgabe, also rund fünf Minuten Sprechen.
> Längere Diktate kamen **mitten im Satz abgeschnitten** heraus, und der 30-%-Wächter hat das nicht
> gemerkt: bei 6.000 Zeichen Eingabe gilt `4200 > 1800`, er hätte erst ab ~14.000 Zeichen Eingabe
> angeschlagen. Genau dieser Bereich — 4.200 bis 14.000 Zeichen — verlor still Text.

Das Modell schafft gemessen ~33 Tokens/s, das Budget-Maximum braucht also gut zwei Minuten; `LLM_TIMEOUT`
liegt deshalb bei 180 s statt der früheren 30. Fällt der Server ganz aus, greift ein
Subprozess-Fallback (`llm_worker.py`); scheitert auch der, bekommst du den regex-bereinigten Text.

## Spracherkennung

Zwei Engines, umschaltbar über **Einstellungen → Erkennung** oder `asr_engine` in `settings.json`:

| | Whisper (Standard) | Apple Speech (`yap`) |
|---|---|---|
| Fachvokabular | **Vokabular-Hinweis möglich** | nicht möglich |
| Tempo | ~1 s pro 20 s Diktat | ~0,2 s |
| Speicher | 2,1 GB im LLM-Server | eigener Systemdienst |
| Download | 1,5 GB einmalig | keiner |

Gemessen an einem deutschen Fachdiktat, live über das Mikrofon:

| Engine | Fachbegriffe | Rohtext |
|---|---|---|
| **Whisper** | **6/6** | „auf Kubernetes … die Edempotenz der Migration" |
| Apple Speech | 3/6 | „auf Kbertes … die Edenpotenz der Mration … Netzgelt nicht" |

Der Unterschied ist nicht nur die Trefferquote: `yap` zerlegt bei laufender Aufnahme ganze Satzteile
(doppelte Fragmente, abgeschnittene Wörter), und **solche Fehler kann keine nachgelagerte Stufe mehr
reparieren** — „Kbertes" ist phonetisch zu weit von „Kubernetes" entfernt. „Edempotenz" fängt das
Glossar dagegen problemlos.

Whisper läuft **im LLM-Server**, nicht in der App: nur dort liegt MLX, das App-Bundle enthält es
absichtlich nicht (24 MB statt mehrerer GB). Nebeneffekt: das Modell bleibt zwischen Diktaten warm,
der Kaltstart von 1,3 s fällt nur beim ersten Diktat an. Die Aufnahme selbst passiert in der App
über `AVAudioRecorder` (16 kHz Mono), das braucht nur `pyobjc-framework-AVFoundation` (~1 MB).

### Speicher freigeben

Beide Modelle zusammen belegen gemessen **5,87 GB** (MLX aktiv + Cache). Wer den
Speicher für andere lokale Modelle braucht, bekommt ihn zurück:

| Aktion | Wirkung |
|---|---|
| **Einstellungen → Modelle entladen** | sofort, gemessen 5,87 GB → 0,00 GB |
| `model_idle_timeout` in `settings.json` | automatisch nach N Sekunden ohne Nutzung (Standard 600, `0` schaltet ab) |

Der Preis ist gering: **2,1 s** für das Sprachmodell, **1,5 s** für Whisper. Beide
laden beim nächsten Diktat von selbst wieder, es geht nichts verloren. Die
Statuszeile im Panel zeigt `LLM bereit — Modelle entladen`, solange der Speicher
frei ist.

> Referenzen löschen genügt **nicht**. MLX hat einen Caching-Allokator — die Puffer
> wandern erst in den Cache und brauchen `mx.clear_cache()`. Und `mlx_whisper` hält
> sein Modell in der Klassenvariable `ModelHolder.model`; ohne die zu leeren bleiben
> 1,62 GB liegen, egal wie oft man den Cache leert.

Statusabfragen zählen bewusst nicht als Nutzung — sonst hätte die Statuszeile der
Menüleiste mit ihrer 5-Sekunden-Aktualisierung das Entladen dauerhaft verhindert.

### Rückfall auf yap

Zweistufig, damit ein Whisper-Problem kein Diktat kostet:

1. **Transkription scheitert** (Server aus, Modell fehlt, Antwort leer) → `yap transcribe` bekommt
   **dieselbe Aufnahme**. Nichts muss wiederholt werden.
2. **Schon die Aufnahme scheitert** (kein Mikrofon, AVFoundation fehlt) → `yap dictate` nimmt selbst
   auf, wie vor der Umstellung.

> Ein leeres Ergebnis zählt dabei ausdrücklich als Fehler. Ein Server, der die
> Transkriptions-Anfrage noch nicht kennt, antwortet mit `ok` und leerem Text — ohne diese Regel
> sah das nach „nichts gesagt" aus und der Rückfall lief nie an.

`mlx-whisper` zieht `torch` mit (~490 MB im `.venv`). Das ist der Preis; im App-Bundle landet davon
nichts.

## Fachvokabular

Die Spracherkennung kennt kein Fachvokabular: aus „Kubernetes" wird „Kuberneetes", aus
„Wärmepumpe" „Werbebombe". Dagegen wirken drei Ebenen — alle gespeist aus `glossary.json`:
dem **Whisper-Hinweis**, dem **phonetischen Abgleich** und dem **System-Prompt** des LLM.

### Das Glossar

Mitgeliefert sind **153 Begriffe in vier Kategorien**: Energiewirtschaft, Softwareentwicklung, KI
und Mathematik, dazu „Eigene" für alles, was man selbst ergänzt. Ausgewählt sind Wörter, die eine
Spracherkennung verhört — Lehnwörter, lange Komposita, Fachnamen —, nicht Alltagswörter, die Whisper
ohnehin richtig schreibt; die erhöhen nur das Risiko von Falschtreffern.

**Sichtbar und bearbeitbar** im Fenster „Fachbegriffe" (`glossary_window.py`, entworfen in
Claude Design): erreichbar über den Knopf 📖 rechts in der Fußzeile des Panels oder
„Einstellungen → Fachbegriffe verwalten…".

| Element | Funktion |
|---|---|
| Kategorien (links) | wechseln, `+ Kategorie`, Rechtsklick: umbenennen, löschen (Begriffe wandern nach „Eigene") |
| Eingabefeld | neuer Begriff in die gewählte Kategorie, ↩ fügt hinzu; ein vorhandener wird gezeigt statt doppelt angelegt |
| Suche | über alle Kategorien |
| ★ | geht zuerst an Whisper |
| „im Hinweis" | erreicht Whisper auch ohne Stern |
| „kurz" | unter 6 Buchstaben: kein Lautabgleich, wirkt nur im Hinweis und in der Bereinigung |
| ✕ | entfernen — mit ⌘Z rückgängig |
| Leiste unten | wie voll der Whisper-Hinweis ist; orange, wenn markierte Begriffe nicht mehr hineinpassen |

Jede Änderung wird sofort gespeichert und wirkt beim nächsten Diktat. Weil die App nur in der
Menüleiste lebt, hat sie kein Hauptmenü — ohne das gingen ⌘C/⌘V/⌘Z in Textfeldern ins Leere; das
Fenster legt deshalb ein unsichtbares Bearbeiten-Menü an.

Format von `glossary.json` (das alte Listenformat wird weiter gelesen und landet in „Eigene"):

```json
{"kategorien": [{"name": "Energiewirtschaft", "begriffe": ["Bilanzkreis", "Wärmepumpe"]}],
 "whisper": ["Wärmepumpe"]}
```

**Whisper-Hinweis** (`glossary.whisper_prompt`). Whisper liest nur ~700 Zeichen — bei 153 Begriffen
passen 45. Markierte zuerst, der Rest **reihum aus allen Kategorien**, damit kein Fachgebiet leer
ausgeht, nur weil es weiter hinten steht. Kleingeschriebenes („asynchron", „künstliche Intelligenz")
nur mit Stern: solche Wörter kennt Whisper, und der Hinweis prägt den Stil der Ausgabe mit. Am
Vorlese-Set: „Werbebombe" → **„Wärmepumpe"**, Fehlerrate unverändert 2,8 %.

**Phonetischer Abgleich** (`glossary.py`). Verglichen wird über die **Kölner Phonetik**, das deutsche
Gegenstück zu Soundex: ähnlich klingende Wörter bekommen denselben Code, „Kuberneetes" und
„Kubernetes" fallen zusammen. Gepflegt wird damit eine Begriffsliste, keine Fehlerliste.

| Diktiert | Ergebnis |
|---|---|
| wir müssen das auf **kuberneetes** deployen | … auf **Kubernetes** deployen |
| die **iddempotenz** fehlt | die **Idempotenz** fehlt |
| der **bilanz kreis** stimmt nicht | der **Bilanzkreis** stimmt nicht |
| die **continious integration** ist rot | die **Continuous Integration** ist rot |

Der Code entsteht aus dem Begriff *ohne* Leerzeichen, und verglichen werden Wortgruppen bis
`GLOSSARY_MAX_WORDS`. Nur so gehen beide Richtungen: „Active Directory" wird als zwei Wörter
gesprochen, „Bilanzkreis" ist eines — kommt aber gern als „bilanz kreis" heraus.

Drei Sicherungen gegen Falschtreffer, denn die Kölner Phonetik ist grob:

- **Mindestlänge** (`GLOSSARY_MIN_CHARS`) — bei drei Buchstaben kollidiert ein Begriff mit halb Deutschland
- **Schreibweise muss ähneln** (`GLOSSARY_MIN_SIMILARITY`) — sonst wird aus einem Zufallstreffer ein nie gesagter Fachbegriff
- **Bei gleichem Code gewinnt der ähnlichste Begriff** — so bleibt „idempotent" das Adjektiv und wird nicht zu „Idempotenz"

Mit dem großen Glossar fielen drei Begriffe heraus, weil der Abgleich Alltagsdeutsch umschrieb:
„Unit-Test" (aus „und ist", „und es"), „Branch" (aus „Branche") und „Claude" (aus „Cloud").
Geprüft an 115 Texten mit 4.470 Wörtern — eigene Diktate, Vorlese-Transkripte, README-Prosa —, und
`test_glossary.py` hält die Fälle fest. Übrig bleibt „durchsetzt" → „Durchsatz", das es schon mit
dem alten Glossar gab.

**System-Prompt** (`glossary.prompt_section`). Dieselbe Liste geht ins Modell, mit der
ausdrücklichen Auflage, keinen Begriff einzusetzen, der nicht gesagt wurde. Die frühere Grenze von
60 Begriffen ist auf 250 gestiegen: mit allen 153 setzte das LLM an 13 echten Diktaten **keinen**
ungesagten Begriff ein, und die Laufzeit blieb gleich — der Prompt wird ohnehin einmal
vorberechnet. Mit 60 hätte es fast nur Energie und Software gesehen. Es fängt auch, was Whisper und
die Phonetik verpassen: aus „Netzeingelte" wurde „das Netzentgelt". Das fängt, was die Phonetik verpasst — „aktive directory" etwa, weil die Kölner Regeln
`c` und `k` an dieser Stelle unterschiedlich codieren:

```
diktiert : schau mal im aktive directory nach ob der nutzer da ist
Ergebnis : Schau mal im Active Directory nach, ob der Nutzer da ist.
```

Das Glossar wird bei jeder Anfrage frisch gelesen — eine Änderung wirkt sofort, ohne Neustart.

### Warum der Füllwörter-Filter geschrumpft ist

`cleanup.py` entfernte einmal auch „also", „halt", „ja", „eigentlich", „eben", „quasi" und
„nicht wahr" — per Regex, kontextblind:

| Diktiert | Nach dem alten Filter |
|---|---|
| das ist **nicht wahr** | „das ist" |
| ich **halt** das für richtig | „ich das für richtig" |
| **eigentlich** hatte ich etwas anderes vor | „hatte ich etwas anderes vor" |

Weil der Filter *vor* dem LLM lief, konnte das Modell nichts retten — es polierte den beschädigten
Satz zu flüssigem, falschem Deutsch. Ob „also" Füllwort oder Konjunktion ist, entscheidet der
Kontext; das kann ein Regex prinzipiell nicht und das Modell sehr wohl. Die Aufgabe steht jetzt im
System-Prompt, mit Beispielen und der Regel „im Zweifel stehen lassen". Im Filter bleiben nur Laute,
die in geschriebenem Deutsch nie ein Wort sind — die dürfen auch dann weg, wenn das LLM ausfällt.

## Tests

```bash
uv sync            # installiert pytest mit (Dev-Gruppe)
uv run pytest      # 193 Tests, ~0,3 s
```

Getestet sind die reinen Funktionen — dort, wo Regressionen die Ausgabe *lautlos*
verschlechtern:

| Datei | Was festgehalten wird |
|---|---|
| `test_cleanup.py` | „das ist nicht wahr" und „ich halt das für richtig" müssen überleben |
| `test_glossary.py` | Kölner Phonetik gegen kanonische Werte, Verhörungen, Falschtreffer, Prompt-Budget, Kategorien, Whisper-Reihenfolge, Alltagsdeutsch mit dem mitgelieferten Glossar |
| `test_glossary_window.py` | Hinzufügen, Doppelte, ★, Löschen mit ⌘Z, Suche, Kategorien — gegen eine temporäre Datei |
| `test_shortcuts.py` | längere Trigger gewinnen; kaputte Datei kostet kein Diktat |
| `test_history.py` | kaputte `history.json` verhindert den App-Start nicht |
| `test_guards.py` | Token-Budget, Längen-Wächter, `<think>`-Blöcke |
| `test_hotkey.py` | Keycode-Auflösung, Layout schlägt US-Tabelle, Fehlermeldungen |
| `test_ui_helpers.py` | Pegel-Skala, Tage der Historie, „42 Wörter · 4,6 s“, Kurzname des Modells |
| `test_guards.py` (Präfix) | der vorberechnete Teil endet vor dem Diktat, nicht vor dem Beispiel im System-Prompt |

Zwei echte Fehler haben die Tests beim Schreiben gefunden: eine kaputte
`shortcuts.json` riss das Diktat mit, und eine kaputte `history.json` verhinderte den
**App-Start**, weil `_refresh_history()` schon in `__init__` läuft. Beide fingen keine
Ausnahme.

## Entwicklung

```bash
uv sync                                    # Dependencies
uv run voice-transcript                    # Menüleisten-App aus dem Quellbaum
uv run python -m voice_transcript          # ein einzelnes Diktat, ohne Menüleiste
uv run python -m voice_transcript.llm_server   # LLM-Server im Vordergrund (zeigt Fehler)
bash build.sh                              # neu bauen und nach /Applications installieren
```

Aus dem Quellbaum gestartet braucht die App keine Berechtigungen für „Voice Transcript", sondern für
das Terminal, aus dem sie läuft.

### Projektstruktur

```
voice_transcript/
├── install.sh                    # Ein-Klick-Installer (Tools, Modell, Build, Autostart)
├── build.sh                      # Rebuild + Installation nach /Applications
├── build_app.spec                # PyInstaller-Konfiguration (MLX bewusst exkludiert)
├── com.voicetranscript.app.plist # LaunchAgent für den Autostart
├── dictate.py                    # Raycast-Script (Fallback ohne Menüleisten-App)
├── icon.icns                     # App-Icon
├── assets/                       # PNG-Fallback-Icons, falls SF Symbols fehlen
├── config/shortcuts.json         # Beispiel-Shortcuts (manuell kopieren)
└── src/voice_transcript/
    ├── menubar.py                # Menüleisten-App (rumps), Einstiegspunkt
    ├── main.py                   # Diktat-Ablauf und Historie
    ├── hotkey.py                 # globaler Hotkey (Carbon), Keycode-Tabelle
    ├── asr.py                    # Engine-Wahl Whisper/yap, zweistufiger Rückfall
    ├── recorder.py               # Mikrofonaufnahme (AVAudioRecorder) für Whisper
    ├── panel.py                  # Panel am Statusitem (Linksklick)
    ├── glossary_window.py        # Fenster „Fachbegriffe“ (Kategorien, Suche, ★, ⌘Z)
    ├── pill.py                   # Aufnahme-Pille (schwebendes HUD während des Diktats)
    ├── permissions.py            # Bedienungshilfen-Status abfragen und anfordern
    ├── applog.py                 # Log nach Application Support
    ├── llm.py                    # Client: Socket + Subprozess-Fallback
    ├── llm_server.py             # persistenter MLX-Server (Unix-Socket)
    ├── llm_worker.py             # Einmal-Aufruf des Modells (Fallback)
    ├── cleanup.py                # Füllwörter-Filter
    ├── shortcuts.py              # Text-Expansion
    ├── notify.py                 # macOS-Benachrichtigungen
    └── config.py                 # Pfade, Modell-Parameter, System-Prompt
```

## Troubleshooting

**Hotkey/Diktieren reagiert nicht mehr, Menü funktioniert**
Früher konnte sich der Zustand verklemmen: fand `stop_dictation()` keinen laufenden `yap`-Prozess,
blieb `_state` auf „Aufnahme"/„Verarbeitung" stehen und die App war bis zum Neustart taub. Der
Zustand wird jetzt freigegeben, sobald der Diktat-Thread weg ist — `app.log` notiert das als
„Verwaister Zustand … zurueckgesetzt". Läuft der Thread noch, bleibt die Sperre korrekt bestehen.

**Hotkey tut nichts, Menü funktioniert**
Der Hotkey braucht keine Berechtigung — eine andere App belegt die Kombination. Die App meldet das
beim Start als Benachrichtigung und notiert es im Log
(`~/Library/Application Support/VoiceTranscript/app.log`). Über `Hotkey ändern…` eine andere wählen.
Der Menütitel zeigt immer die aktuell registrierte Kombination.

**„Text im Clipboard — bitte ⌘V drücken"**
Bedienungshilfen fehlen. Im Menü `⚠ Bedienungshilfen fehlen` anklicken, in der geöffneten Liste
„Voice Transcript" aktivieren. Nach einem Rebuild ist der Eintrag ungültig, obwohl er aktiviert
aussieht — dann aus- und wieder einschalten (siehe „Berechtigungen erteilen"). Der Text liegt im
Clipboard, `⌘V` funktioniert also weiterhin.

Das Einfügen prüft die Berechtigung **nicht** vorab, sondern versucht es und wertet erst den
Fehlschlag aus: `AXIsProcessTrusted` liefert im laufenden Prozess einen veralteten Wert, ein
Vorab-Check hätte das Einfügen also auch nach dem Erteilen weiter blockiert. Der genaue Grund steht
in `app.log`.

**„Kein Text erkannt"**
`yap` liefert nichts. Direkt testen:

```bash
yap dictate            # sprechen, dann Ctrl+C
```

Kommt hier nichts, fehlen Mikrofon- oder Spracherkennungs-Rechte, oder `yap` ist nicht installiert
(`brew install yap`).

**Text ist da, aber nur grob bereinigt**
Der LLM-Server läuft nicht — Interpunktion und Absätze fehlen dann. Prüfen:

```bash
ls -l /tmp/voice_transcript_llm.sock          # Socket vorhanden?
cat /tmp/voice_transcript_llm.pid             # Server-PID
uv run python -m voice_transcript.llm_server  # im Vordergrund starten, Fehler sichtbar
```

Häufigste Ursache: das Repo wurde verschoben oder gelöscht, `project_dir` zeigt ins Leere. Dann
`bash build.sh` erneut ausführen.

**LLM-Modell lädt nicht**
Beim ersten Start braucht es Internet für ~5,2 GB. Cache liegt unter
`~/.cache/huggingface/hub/models--mlx-community--gemma-4-e4b-it-4bit/`.

**App startet nicht / kein Icon**
Vermutlich läuft schon eine Instanz — die App verhindert Doppelstarts über
`/tmp/voice_transcript_menubar.pid`. Aufräumen:

```bash
pkill -f "Voice Transcript"; rm -f /tmp/voice_transcript_menubar.pid
open "/Applications/Voice Transcript.app"
```

**Umlaute falsch**
Die App setzt `LANG=de_DE.UTF-8` selbst. Falls doch: System-Locale auf UTF-8 prüfen.

## Grenzen

- **Deutsch.** System-Prompt und Füllwörter-Filter sind auf Deutsch ausgelegt.
- **Apple Silicon.** MLX gibt es nicht für Intel-Macs.
- **Das Repo muss liegen bleiben** — siehe oben, die `.app` allein genügt nicht.
- **`dictate.py` diktiert immer selbst.** Es startet einen eigenen Durchlauf, unabhängig von der
  Menüleisten-App — braucht also auch das Modell neu. Für den Alltag ist der globale Hotkey der Weg.

## Technologie

| Komponente | Technologie |
|-----------|-------------|
| Spracherkennung | [Whisper large-v3-turbo](https://huggingface.co/mlx-community/whisper-large-v3-turbo) via MLX, Rückfall [yap](https://github.com/finnvoor/yap) |
| Aufnahme | `AVAudioRecorder` (PyObjC), 16 kHz Mono |
| LLM | [MLX](https://github.com/ml-explore/mlx) + [Gemma 4 E4B (4-bit)](https://huggingface.co/mlx-community/gemma-4-e4b-it-4bit) |
| Menüleiste | [rumps](https://github.com/jaredks/rumps) (Menü) + `NSPanel` (Panel) |
| Hotkey | Carbon `RegisterEventHotKey` (via `ctypes`, ohne Berechtigung) |
| Berechtigungs-Status | `AXIsProcessTrusted` (via `ctypes`, kein zusätzliches pyobjc-Paket) |
| Paketmanager | [uv](https://docs.astral.sh/uv/) |
| App-Bundle | [PyInstaller](https://pyinstaller.org/) |
