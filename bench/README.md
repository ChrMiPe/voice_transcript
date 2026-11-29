# Prüfstand Spracherkennung

Vergleicht offene Spracherkennungsmodelle mit dem heutigen Whisper turbo der App,
auf eigenen deutschen Aufnahmen. Eigenes uv-Projekt mit eigener `.venv`: die
Abhängigkeiten der App (`../pyproject.toml`, `../uv.lock`) bleiben unberührt.

## Einrichten

```bash
cd bench
uv sync
```

Die Modelle landen beim ersten Lauf im normalen HF-Cache (`~/.cache/huggingface`).
Alle Standard-Engines zusammen sind rund 26 GB groß, davon allein 12 GB für Nemotron.

## Ausführen

```bash
uv run python run.py --list                                   # Engines und Sets
uv run python run.py                                          # Standard-Engines, alle Sets
uv run python run.py --sets vorlesen,alltag                   # nur bestimmte Sets
uv run python run.py --engines whisper-turbo-glossar,parakeet-v3
uv run python run.py --report results/A.json results/B.json   # Tabellen aus alten Läufen zusammenführen
```

Jede Engine läuft in einem eigenen Prozess (`worker.py`): Spitzenspeicher sauber,
keine Reste der vorherigen Engine, immer nur ein Modell geladen. Vor dem ersten
großen Modell (Nemotron) gibt `run.py` die Modelle des App-Servers frei
(`unload_models()`, App und Server laufen weiter; abschalten mit `--no-unload-app`).
Vor der Messung transkribiert jede Engine einmal die ersten 3 s der ersten Datei
zum Aufwärmen (`--no-warmup` schaltet das ab).

Ergebnis: `results/<zeitstempel>.json` (alle Texte, Zeiten, Kennzahlen pro Datei)
und Markdown-Tabellen auf stdout.

## Testsets

```
testset/
  smoke/      01.wav + 01.txt          Rauchtest (Mac-TTS-Stimme, 25 s)
  vorlesen/   <id>.wav + <id>.txt      vorgelesene Texte mit Fachbegriffen
  alltag/     <id>.wav + <id>.txt      freies Diktat, wie im Alltag
  robust/     stille_8s, rauschen_8s   Referenz leer: jede Ausgabe ist Halluzination
```

- Pro Aufnahme eine WAV-Datei und eine gleichnamige `.txt` mit dem Referenztext
  (UTF-8, wörtlich, mit Satzzeichen wie gewünscht). Leere `.txt` = in der Aufnahme
  wird nichts gesagt.
- Am besten 16 kHz, mono, 16 bit (so nimmt die App auf). Andere Formate werden
  beim Lesen umgerechnet.
- `robust/` erzeugt `uv run python make_testset.py` (8 s digitale Stille, 8 s
  rosa Rauschen bei −50 dBFS).
- `vorlesen/` füllt `uv run python bench/vorlesen.py` (aus dem Repo-Wurzelverzeichnis,
  Sätze aus `saetze_vorlesen.txt`), `alltag/` füllt `bench/alltag_uebernehmen.py`
  aus den in der App behaltenen und korrigierten Aufnahmen.
- Eigene Sets: einfach einen weiteren Ordner unter `testset/` anlegen.

## Kennzahlen

- **WER** (jiwer) nach Normalisierung: Kleinschreibung, Satzzeichen inkl. „“ und
  Gedankenstrichen zu Leerzeichen, Apostrophe entfernt, Leerraum zusammengefasst.
  Zahlen werden nicht vereinheitlicht („5" gegen „fünf" ist ein Fehler). Pro Set
  über alle Wörter gerechnet, zusätzlich pro Datei.
- **Fachbegriffe**: Glossarbegriffe (App-Glossar, sonst `../config/glossary.json`),
  die in der Referenz vorkommen (ganzes Wort/ganze Wortgruppe, Groß-/Kleinschreibung
  egal) — wie viele davon die Hypothese auch enthält.
- **Laden s, RTF** (Rechenzeit / Audiodauer), **Peak GB** (`mx.get_peak_memory()`,
  inkl. Gewichte; dazu `max_rss_gb` im JSON).
- **Robustheit**: Wiederholungsschleife (dasselbe Wort oder dieselbe Wortgruppe bis
  4 Wörter ≥ 5× hintereinander), Ersatz-/Steuerzeichen (U+FFFD), Halluzination bei
  leerer Referenz.
- **Streaming** (`voxtral-realtime`, `nemotron-streaming`): Audio wird in 80-ms-Stücken
  im Takt der Uhr eingespeist. TTFT = erster Text ab Stream-Beginn, Latenz = letzter
  Chunk bis fertiger Text, RTF* = Summe der Rechenzeit (unter 1 heißt: hält Echtzeit).

## Engines

| Key | Modell | Kontext |
|---|---|---|
| whisper-turbo | mlx-community/whisper-large-v3-turbo | – |
| whisper-turbo-glossar | dto. | `initial_prompt` wie die App (max. 700 Zeichen) |
| whisper-turbo-app | dto. | wie oben plus `drop_invented_ending()` der App |
| whisper-large-v3-glossar | mlx-community/whisper-large-v3-mlx | `initial_prompt` |
| voxtral-3b | efficient-speech/Voxtral-Mini-3B-2507-MLX-INT4 | keiner (Transkriptionsmodus) |
| parakeet-v3 | mlx-community/parakeet-tdt-0.6b-v3 | keiner |
| nemotron-30b | mchen04/Nemotron-3.5-Transcribe-30B-A4B-REAP64-mixed4bit-MLX | – |
| nemotron-30b-kontext | dto. | „Transcribe with punctuation and capitalization. Context terms: …" |
| voxtral-realtime | mlx-community/Voxtral-Mini-4B-Realtime-2602-4bit | keiner |
| nemotron-streaming | mlx-community/nemotron-3.5-asr-streaming-0.6b | keiner (nur Sprache de-DE) |

Nicht im Standardlauf: `voxtral-3b-8bit` (Gegenprobe zum INT4-Build, 5,6 GB) und
`nemotron-30b-nativ4bit` (offizieller mlx-audio-Weg, 19 GB: passt nicht neben die App).

Besonderheiten:

- Nemotron 30B läuft über den Inferenzcode im Modell-Repo (`nemotron_mlx/`), weil
  mlx-audio das REAP-Format nicht lädt. Der Build ist mit **englischen** Daten auf
  64 von 128 Experten beschnitten — auf Deutsch rutscht er ins Englische.
- Der Voxtral-INT4-Build hat mlx-voxtral-Gewichtsnamen; `engines.py` benennt sie
  beim Laden um (`strict=True` prüft, dass alles ankommt).

## Neu auswerten ohne Modelle

Wurde frei diktiert statt vorgelesen, stimmen die Referenzen nicht. Dann `testset/<set>/NN.txt`
korrigieren (die Vorlage bleibt als `NN.vorlage.txt`) und den Lauf neu auswerten:

```bash
uv run python auswerten.py results/<lauf>.json --set vorlesen
```

Das rechnet WER, Zeichenfehlerrate ohne Leerzeichen (unempfindlich für „Viertelstunden-Raster"
gegen „Viertelstundenraster") und Fachwörter außerhalb des Glossars aus den gespeicherten Ausgaben
neu. Die Normalisierung zählt „bzw."/„beziehungsweise", „ca."/„circa", „ms"/„Millisekunden" und
„%"/„Prozent" als dasselbe.
