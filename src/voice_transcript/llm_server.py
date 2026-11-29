"""Persistenter LLM-Server — laed das Modell einmal und wartet auf Anfragen via Unix-Socket."""

import gc
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import wave

from voice_transcript.applog import log
from voice_transcript.cleanup import strip_prompt_markers
from voice_transcript.glossary import prompt_section, whisper_prompt
from voice_transcript.config import (
    LOOKUP_DRAFT_TOKENS,
    MIN_LENGTH_RATIO,
    MLX_MAX_TOKENS,
    MLX_MODEL,
    MLX_TEMPERATURE,
    SYSTEM_PROMPT,
    TOKEN_BUDGET_FACTOR,
    TOKEN_BUDGET_MARGIN,
    USER_TEMPLATE,
    MODEL_IDLE_CHECK_INTERVAL,
    MODEL_IDLE_TIMEOUT,
    WHISPER_LANGUAGE,
    WHISPER_MAX_OVERHANG,
    WHISPER_MIN_VOICED,
    WHISPER_MODEL,
    WHISPER_VOICE_LEVEL,
    load_settings,
)

SOCKET_PATH = "/tmp/voice_transcript_llm.sock"
PID_FILE = "/tmp/voice_transcript_llm.pid"


def _whisper_holder():
    """mlx_whispers Modell-Halter, oder None wenn Whisper nie benutzt wurde.

    Bewusst ueber sys.modules statt per import: ein `import mlx_whisper.transcribe`
    nur zum Nachsehen kostet gemessen 0,56 s und laedt 1.500 Module — bei jeder
    Statusabfrage waere das der falsche Preis fuer eine Ja/Nein-Frage.
    """
    modul = sys.modules.get("mlx_whisper.transcribe")
    return getattr(modul, "ModelHolder", None) if modul is not None else None


# Denk-Bloecke beider Modellfamilien: Qwen schreibt <think>…</think>, Gemma 4
# <|channel>thought…<channel|>. Abgeschaltet ist das Denken per enable_thinking,
# aber Gemma hat im Test auch ohne den Schalter von sich aus gedacht — und dieser
# Text darf nie im Editor landen.
_DENKEN = re.compile(r"<think>.*?</think>|<\|channel>.*?<channel\|>", re.DOTALL)


def strip_thinking(text):
    return _DENKEN.sub("", text).strip()


# ─── Prompt-Lookup-Dekodieren ───
#
# Bereinigen heisst meist abschreiben: in 12 von 20 Diktaten der Historie gab das
# Modell den Text wortgleich zurueck. Statt Token fuer Token zu raten, schlaegt der
# Server die naechsten Tokens direkt aus dem Diktat vor, und das Modell prueft alle
# in einem Rechenschritt. Passt ein Vorschlag nicht, gilt ab dort die Vorhersage
# des Modells, und der Cache wird um die verworfenen Tokens zurueckgespult.
#
# Damit das Zurueckspulen geht, braucht Gemma 4 einen anderen Cache: seine 20
# Gleitfenster-Schichten (512 Tokens) nutzen in mlx-lm einen RotatingKVCache, und
# der ist nicht mehr zurueckspulbar, sobald er einmal uebergelaufen ist — bei 520
# Tokens System-Prompt also schon vor dem ersten Wort. Das war vermutlich auch der
# Grund, warum spekulatives Dekodieren mit Gemma im Oktober die Ausgabe veraendert
# hat. Ein unbegrenzter Cache mit Fenster-Maske rechnet dasselbe und laesst sich
# jederzeit kuerzen.

def find_draft(context, source, pointer, k):
    """Die naechsten k Tokens der Quelle, die auf das Ende von `context` folgen.

    Gesucht wird das laengste passende Endstueck (3, 2, dann 1 Token), zuerst ab
    `pointer` — die Ausgabe laeuft der Quelle meist der Reihe nach hinterher —,
    dann ueberall. Rueckgabe: (vorschlag, position_hinter_dem_treffer).
    """
    for g in (3, 2, 1):
        if len(context) < g:
            continue
        ende = context[-g:]
        for start in (pointer, 0):
            for i in range(max(start - g, 0), len(source) - g + 1):
                if source[i:i + g] == ende:
                    return source[i + g:i + g + k], i + g
    return [], pointer


_WINDOWED_CACHE = None


def _windowed_cache_class():
    """KVCache, bei dem die Maske das Gleitfenster durchsetzt — auch bei N == 1.

    Erst bei Bedarf gebaut: die App importiert dieses Modul ohne mlx.
    """
    global _WINDOWED_CACHE
    if _WINDOWED_CACHE is None:
        from mlx_lm.models.base import create_causal_mask
        from mlx_lm.models.cache import KVCache

        class WindowedKVCache(KVCache):
            def __init__(self, window):
                super().__init__()
                self.window = window

            def make_mask(self, N, window_size=None, return_array=False, **kw):
                fenster = window_size or self.window
                if fenster and self.offset + N > fenster:
                    return create_causal_mask(N, self.offset, window_size=fenster)
                return super().make_mask(N, window_size=window_size,
                                         return_array=return_array, **kw)

        _WINDOWED_CACHE = WindowedKVCache
    return _WINDOWED_CACHE


def make_exact_cache(model):
    """Cache-Liste wie make_prompt_cache, aber ueberall zurueckspulbar."""
    from mlx_lm.models.cache import RotatingKVCache, make_prompt_cache

    klasse = _windowed_cache_class()
    return [klasse(c.max_size) if isinstance(c, RotatingKVCache) else c
            for c in make_prompt_cache(model)]


def lookup_decode(model, cache, prompt_ids, source_ids, max_tokens, eos_ids, k):
    """Gierig dekodieren mit Vorschlaegen aus source_ids.

    cache enthaelt bereits alles vor prompt_ids. Rueckgabe: (tokens, am_ende),
    am_ende False heisst: an max_tokens gestossen, die Ausgabe ist abgeschnitten.
    """
    import mlx.core as mx

    if len(prompt_ids) > 1:
        model(mx.array(prompt_ids[:-1])[None], cache=cache)
    letztes = prompt_ids[-1]
    aus = []
    zeiger = 0
    while len(aus) < max_tokens:
        if aus:
            vorschlag, pos = find_draft(aus, source_ids, zeiger, k)
        else:
            vorschlag, pos = list(source_ids[:k]), 0
        vorschlag = vorschlag[:max(0, max_tokens - len(aus) - 1)]

        logits = model(mx.array([letztes] + vorschlag)[None], cache=cache)
        vorhersage = mx.argmax(logits[0], axis=-1).tolist()

        n = 0
        while n < len(vorschlag) and vorschlag[n] == vorhersage[n]:
            n += 1
        if len(vorschlag) > n:
            for c in cache:
                c.trim(len(vorschlag) - n)
        if n:
            zeiger = pos + n

        for t in vorschlag[:n] + [vorhersage[n]]:
            if t in eos_ids:
                return aus, True
            aus.append(t)
        letztes = aus[-1]
    return aus, False


def drop_invented_ending(ergebnis, samples, rate):
    """Whispers Text ohne den Schluss, den das Modell erfunden hat.

    Geprueft wird von hinten, und nur bis zum ersten echten Segment — mittendrin
    wird nie etwas verworfen. Ein Segment am Ende faellt weg, wenn

    - es mehr als WHISPER_MAX_OVERHANG hinter der Aufnahme endet: das Modell hat
      Zeitstempel in den Auffuellbereich gesetzt, oder
    - in seiner Zeitspanne nicht gesprochen wird. Das braucht es zusaetzlich,
      weil Whisper ohne Zeitstempel das Ende auf das Aufnahmeende setzt — „Frau,
      Frau, Frau…" kam so am ersten Merkmal vorbei.

    Die zwei ergaenzen sich auch im Fehlerfall: in einem Raum, der so laut ist wie
    die Stimme, haelt die Pegelpruefung alles fuer Sprache und laesst stehen. Der
    Zeitstempel greift dann weiter.

    Der Gesamttext ist nichts anderes als die Segmente hintereinander (gemessen in
    108 von 108 Laeufen), also laesst sich ein Segment weglassen, ohne den Rest
    anzufassen. Wird nichts verworfen, bleibt Whispers Text unveraendert.
    """
    import numpy as np

    segmente = list(ergebnis.get("segments") or [])
    dauer = len(samples) / rate

    rahmen = max(int(rate * 0.03), 1)
    rahmen_s = rahmen / rate
    anzahl = len(samples) // rahmen
    pegel = np.sqrt((samples[: anzahl * rahmen].reshape(anzahl, rahmen) ** 2).mean(axis=1))
    schwelle = np.percentile(pegel, 95) * WHISPER_VOICE_LEVEL if anzahl else 0.0
    stimmhaft = pegel > schwelle

    def gesprochen(von, bis):
        return float(stimmhaft[max(int(von / rahmen_s), 0):int(np.ceil(bis / rahmen_s))].sum()) * rahmen_s

    verworfen = False
    while segmente:
        segment = segmente[-1]
        text = segment["text"].strip()
        ueberhang = segment["end"] - dauer
        von, bis = segment["start"], min(segment["end"], dauer)
        if text:
            if ueberhang > WHISPER_MAX_OVERHANG:
                grund = f"endet {ueberhang:.1f}s nach der Aufnahme"
            elif gesprochen(von, bis) < WHISPER_MIN_VOICED:
                grund = f"keine Sprache zwischen {von:.1f}s und {bis:.1f}s"
            else:
                break
            log(f"Whisper-Schluss verworfen ({grund}): „{text}“")
        segmente.pop()
        verworfen = True

    if not verworfen:
        return (ergebnis.get("text") or "").strip()
    return "".join(s["text"] for s in segmente).strip()


_LATEIN = re.compile(r"[A-Za-zÄÖÜäöüß]")


def drop_foreign_script(text):
    """Leerer Text, wenn kein einziger lateinischer Buchstabe darin steht.

    Bei Rauschen gibt Whisper trotz language="de" gelegentlich Zeichen anderer
    Schriften aus — gemessen „예・あ •" auf 8 s Rauschen, in der Historie stand
    einmal eine Zeile „����". Ein deutsches Diktat ohne einen Buchstaben ist keins;
    leer loest es denselben Weg aus wie Stille („Nichts erkannt") statt Zeichensalat
    einzufuegen. Gemischte Texte bleiben unangetastet.
    """
    if text and not _LATEIN.search(text):
        log(f"Whisper-Ausgabe ohne lateinische Buchstaben verworfen: „{text[:40]}“")
        return ""
    return text


class LLMServer:
    def __init__(self):
        self.model = None
        self.tokenizer = None
        self.sampler = None
        self._lock = threading.Lock()
        # Ein fester Thread fuer alle MLX-Arbeit, siehe _auf_mlx().
        self._mlx = None
        self._last_used = time.monotonic()
        # Vorberechneter System-Prompt (KV-Cache) und der Text, aus dem er entstand.
        # Siehe _prefix_cache().
        self._prefix = None
        self._prefix_kv = None

    def load_model(self):
        """Laedt das Sprachmodell, falls noetig. Mehrfachaufruf ist harmlos."""
        if self.model is not None:
            return

        from mlx_lm import load
        import mlx_lm.sample_utils as su

        self.model, self.tokenizer = load(MLX_MODEL)
        self.sampler = su.make_sampler(temp=MLX_TEMPERATURE)
        log("Sprachmodell geladen")

    def unload_models(self):
        """Gibt beide Modelle frei. Rueckgabe: freigegebene Gigabyte.

        Nur die Referenzen zu loeschen reicht nicht — MLX hat einen Caching-
        Allokator, die Puffer wandern erst in den Cache. Und `mlx_whisper` haelt sein
        Modell in der Klassenvariable ModelHolder.model; ohne die zu leeren bleiben
        gemessen 1,62 GB liegen, egal wie oft man clear_cache() ruft.

        Gemessen: 5,87 GB belegt -> 0,00 GB nach diesem Aufruf.
        """
        import mlx.core as mx

        with self._lock:
            vorher = (mx.get_active_memory() + mx.get_cache_memory()) / 1e9

            self.model = None
            self.tokenizer = None
            self.sampler = None
            self._prefix = None
            self._prefix_kv = None

            halter = _whisper_holder()
            if halter is not None:
                halter.model = None
                halter.model_path = None

            gc.collect()
            mx.clear_cache()
            nachher = (mx.get_active_memory() + mx.get_cache_memory()) / 1e9

        frei = vorher - nachher
        log(f"Modelle entladen — {frei:.2f} GB freigegeben (jetzt {nachher:.2f} GB)")
        return frei

    def models_loaded(self):
        """Ob ueberhaupt etwas im Speicher liegt."""
        halter = _whisper_holder()
        return {
            "lm": self.model is not None,
            "whisper": halter is not None and halter.model is not None,
        }

    def _idle_timeout(self):
        """Aus der Konfiguration, damit eine Aenderung ohne Serverneustart wirkt."""
        try:
            wert = int(load_settings().get("model_idle_timeout", MODEL_IDLE_TIMEOUT))
        except (TypeError, ValueError):
            return MODEL_IDLE_TIMEOUT
        return max(0, wert)

    def _auf_mlx(self, fn, *args, **kwargs):
        """Fuehrt fn auf dem einen MLX-Thread aus und wartet auf das Ergebnis.

        MLX bindet Arrays an den Stream des Threads, in dem sie entstehen. Jede
        Verbindung bekommt hier einen eigenen Thread — solange ein Modell im selben
        Thread geladen und benutzt wurde, fiel das nicht auf. Mit dem Vorladen
        entstanden die Modelle in einem Thread und wurden im naechsten benutzt:
        „There is no Stream(gpu, 1) in current thread", Whisper und die Bereinigung
        scheiterten, und die App wich auf yap und den langsamen Einzelprozess aus.
        Ein einziger Thread fuer alles beendet das grundsaetzlich.
        """
        if self._mlx is None:
            import concurrent.futures

            self._mlx = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="mlx")
        return self._mlx.submit(fn, *args, **kwargs).result()

    def _idle_watchdog(self):
        """Entlaedt die Modelle nach Untaetigkeit.

        Statusabfragen zaehlen bewusst *nicht* als Nutzung — sonst haette die
        Menueleiste mit ihrer Statusanzeige das Entladen dauerhaft verhindert.
        """
        while True:
            time.sleep(MODEL_IDLE_CHECK_INTERVAL)
            grenze = self._idle_timeout()
            if not grenze:
                continue
            if not any(self.models_loaded().values()):
                continue
            if time.monotonic() - self._last_used < grenze:
                continue
            try:
                self._auf_mlx(self.unload_models)
            except Exception as e:
                log(f"Entladen fehlgeschlagen: {type(e).__name__}: {e}")

    def _load_whisper(self):
        """Laedt Whisper in mlx_whispers Modell-Halter, ohne etwas zu transkribieren."""
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        # Dieselben Argumente wie transcribe() unten (fp16=True): sonst laedt der
        # erste echte Aufruf das Modell ein zweites Mal.
        ModelHolder.get_model(WHISPER_MODEL, mx.float16)

    def warmup(self, whisper=True, lm=True):
        """Laedt die Modelle vorab, waehrend der Nutzer noch spricht.

        Die App ruft das beim Start der Aufnahme. Laut app.log ist bei diesem
        Nutzungsmuster fast jedes Diktat das erste nach dem Entladen: ohne Vorladen
        kamen nach dem Stoppen gemessen 1,2 s fuer Whisper und 3,3 s fuer Gemma
        dazu.

        Zwei getrennte Sperr-Abschnitte, Whisper zuerst: bei einem kurzen Diktat
        kommt die Transkription, waehrend Gemma noch laedt — sie soll dann nicht
        auf das Sprachmodell warten, das sie gar nicht braucht.
        """
        self._last_used = time.monotonic()
        if whisper:
            with self._lock:
                try:
                    self._load_whisper()
                except Exception as e:
                    log(f"Whisper-Vorladen fehlgeschlagen: {type(e).__name__}: {e}")
        if lm:
            with self._lock:
                self.load_model()
                prefix = self._prompt_prefix()
                if prefix:
                    self._prefix_cache(prefix)

    def transcribe(self, wav_path):
        """Transkribiert eine WAV-Datei mit Whisper. Rueckgabe: (text, fehler).

        Whisper laeuft hier und nicht in der App, weil das App-Bundle MLX
        absichtlich nicht enthaelt (siehe build_app.spec/excludes) — derselbe Grund,
        aus dem dieser Server ueberhaupt existiert. Nebeneffekt: das Modell bleibt
        zwischen Diktaten warm, ein Kaltstart kostet nur beim ersten Mal.
        """
        self._last_used = time.monotonic()

        if not os.path.exists(wav_path):
            return None, f"Aufnahme nicht gefunden: {wav_path}"

        try:
            import mlx_whisper
            import numpy as np
        except ImportError as e:
            return None, f"Whisper nicht verfuegbar: {e}"

        try:
            with wave.open(wav_path) as handle:
                frames = handle.getnframes()
                if not frames:
                    return None, "Aufnahme ist leer"
                rohdaten = handle.readframes(frames)
                rate = handle.getframerate()
        except (OSError, wave.Error) as e:
            return None, f"Aufnahme nicht lesbar: {type(e).__name__}: {e}"

        samples = np.frombuffer(rohdaten, dtype=np.int16).astype(np.float32) / 32768.0

        # Der Vokabular-Hinweis ist der eigentliche Gewinn gegenueber Apple Speech:
        # gemessen 8/10 auf 10/10 Fachbegriffe, und er kostet keine Zeit (1,27s zu
        # 1,29s auf 20s Audio).
        hinweis = whisper_prompt() or None

        # Serialisiert wie die Textbereinigung: beide Modelle teilen die GPU.
        with self._lock:
            try:
                ergebnis = mlx_whisper.transcribe(
                    samples,
                    path_or_hf_repo=WHISPER_MODEL,
                    language=WHISPER_LANGUAGE,
                    fp16=True,
                    initial_prompt=hinweis,
                )
            except Exception as e:
                log(f"Whisper fehlgeschlagen: {type(e).__name__}: {e}")
                return None, f"{type(e).__name__}: {e}"

        # Bleibt danach nichts uebrig, war die Aufnahme nur Stille — der leere Text
        # loest in asr.py denselben Rueckfall aus wie ein Fehler.
        return drop_foreign_script(drop_invented_ending(ergebnis, samples, rate)), None

    def _token_budget(self, text):
        """Obergrenze fuer die Ausgabe, an der Eingabe bemessen.

        Bereinigen heisst nicht erfinden — die Ausgabe ist ungefaehr so lang wie
        die Eingabe, mit etwas Luft fuer Interpunktion und Absaetze. Ein fester
        Deckel von 1024 Tokens hat lange Diktate stumm abgeschnitten: bei 4,10
        Zeichen pro Token (gemessen mit dem damaligen Qwen-Tokenizer) waren das
        ~4.200 Zeichen, also rund fuenf Minuten Sprechen.
        """
        prompt_tokens = len(self.tokenizer.encode(text))
        budget = int(prompt_tokens * TOKEN_BUDGET_FACTOR) + TOKEN_BUDGET_MARGIN
        return min(budget, MLX_MAX_TOKENS)

    def _render_prompt(self, text):
        # Glossar bei jeder Anfrage frisch: so wirkt eine Aenderung an
        # glossary.json sofort, ohne den Server neu zu starten.
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT + prompt_section()},
            {"role": "user", "content": USER_TEMPLATE.format(text=text)},
        ]
        return self.tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=False,
            enable_thinking=False,
        )

    def _prompt_prefix(self):
        """Der Teil des Prompts, der bei jedem Diktat gleich ist.

        Alles bis zum Beginn des Transkripts: Chat-Rahmen, System-Prompt, Glossar.
        Ermittelt mit einem Platzhalter statt am echten Text, und von hinten —
        der System-Prompt enthaelt im Beispiel selbst eine <transkript>-Markierung,
        und ein Diktat koennte eine enthalten.

        None, wenn sich der Teil nicht abgrenzen laesst (etwa weil ein Chat-Template
        die Markierung umschreibt) — dann laeuft die Bereinigung wie frueher ohne
        Cache, statt zu scheitern.
        """
        probe = self._render_prompt("")
        stelle = probe.rfind(USER_TEMPLATE.split("{text}")[0])
        return probe[:stelle] if stelle > 0 else None

    def _prefix_cache(self, prefix):
        """KV-Cache des System-Prompts als Kopie — vorberechnet und wiederverwendet.

        Der System-Prompt samt Glossar sind gemessen 520 Tokens, das Vorfuellen
        kostete bei jedem Diktat rund 1 s. Jetzt nur noch einmal; neu berechnet
        wird nur, wenn sich der Text aendert (Glossar bearbeitet) oder nach dem
        Entladen.

        Die Kopie ist noetig, weil die Generierung den Cache fortschreibt. Die
        Tokens sind mit und ohne Cache identisch (gemessen an 8 Diktaten); die
        Ausgabe kann bei gieriger Dekodierung in Einzelfaellen leicht abweichen
        (2 von 6 Texten, gleichwertige Formulierung), weil der Prompt in zwei
        Stuecken statt einem durchgerechnet wird. Im Betrieb wird ohnehin mit
        Temperatur gesampelt.

        Nur unter self._lock aufrufen.
        """
        import copy

        import mlx.core as mx

        if self._prefix != prefix or self._prefix_kv is None:
            ids = self.tokenizer.encode(prefix, add_special_tokens=False)
            # Zurueckspulbar, weil lookup_decode verworfene Vorschlaege wieder
            # aus dem Cache nimmt.
            cache = make_exact_cache(self.model)
            self.model(mx.array(ids)[None], cache=cache)
            mx.eval([c.state for c in cache])
            self._prefix, self._prefix_kv = prefix, cache
        return copy.deepcopy(self._prefix_kv)

    def generate(self, text):
        """Bereinigt den Text. Rueckgabe: (ergebnis, hinweis).

        `hinweis` ist None im Normalfall, sonst der Grund, warum die
        LLM-Bereinigung verworfen wurde — der Aufrufer meldet das dem Nutzer.
        """
        self._last_used = time.monotonic()

        # Laden, Prompt-Bau und Generierung liegen zusammen in der Sperre. Laed man
        # davor, kann ein Entladen dazwischenfunken und die Generierung bekommt
        # None statt eines Modells.
        with self._lock:
            # Nach dem Entladen hier wieder hochfahren — kostet gemessen 2,1 s.
            self.load_model()

            prompt = self._render_prompt(text)
            prefix = self._prompt_prefix()
            if prefix and prompt.startswith(prefix):
                cache = self._prefix_cache(prefix)
                prompt_ids = self.tokenizer.encode(prompt[len(prefix):], add_special_tokens=False)
            else:
                cache = make_exact_cache(self.model)
                bos = getattr(self.tokenizer, "bos_token", None)
                prompt_ids = self.tokenizer.encode(
                    prompt, add_special_tokens=bos is None or not prompt.startswith(bos))
            max_tokens = self._token_budget(text)
            quelle = self.tokenizer.encode(text, add_special_tokens=False)

            # Wie frueher mit stream_generate muss erkennbar bleiben, ob das Modell
            # fertig war oder ans Limit gestossen ist — ein abgeschnittener Satz
            # sieht wie ein fertiger aus.
            tokens, am_ende = self._decode(cache, prompt_ids, quelle, max_tokens)
            raw = self.tokenizer.decode(tokens)

        truncated = not am_ende
        # Vor den Pruefungen, nicht danach: eine Ausgabe, die nur aus den
        # Markierungen besteht, soll als „leer" gelten und den Rohtext ziehen.
        result = strip_prompt_markers(strip_thinking(raw))

        if truncated:
            # Ein halber Satz ist schlimmer als ein unbereinigter ganzer.
            log(
                f"LLM-Ausgabe am Limit abgeschnitten ({len(tokens)}/"
                f"{max_tokens} Tokens) — nehme den unbereinigten Text"
            )
            return text, "Text zu lang für die LLM-Bereinigung"

        if not result:
            log("LLM-Ausgabe leer — nehme den unbereinigten Text")
            return text, "LLM lieferte kein Ergebnis"

        # Deutlich kuerzer als die Eingabe heisst: das Modell hat zusammengefasst
        # oder halluziniert, statt zu bereinigen.
        if len(result) < len(text) * MIN_LENGTH_RATIO:
            log(
                f"LLM-Ausgabe zu kurz ({len(result)} statt mind. "
                f"{int(len(text) * MIN_LENGTH_RATIO)} Zeichen) — nehme den unbereinigten Text"
            )
            return text, "LLM-Ergebnis verworfen (zu kurz)"

        return result, None

    def _decode(self, cache, prompt_ids, source_ids, max_tokens):
        """Gierig mit Prompt-Lookup. Rueckgabe: (tokens, am_ende)."""
        eos = getattr(self.tokenizer, "eos_token_ids", None) or [self.tokenizer.eos_token_id]
        return lookup_decode(self.model, cache, prompt_ids, source_ids, max_tokens,
                             set(eos), LOOKUP_DRAFT_TOKENS)

    def handle_client(self, conn):
        try:
            # Protokoll: 4 Bytes Laenge (big-endian), dann JSON-Payload
            header = b""
            while len(header) < 4:
                chunk = conn.recv(4 - len(header))
                if not chunk:
                    return
                header += chunk

            msg_len = struct.unpack(">I", header)[0]

            data = b""
            while len(data) < msg_len:
                chunk = conn.recv(min(4096, msg_len - len(data)))
                if not chunk:
                    return
                data += chunk

            request = json.loads(data.decode("utf-8"))
            # Ohne "action" ist es eine Bereinigungs-Anfrage — so war das Protokoll
            # vorher, und aeltere Aufrufer sollen weiter funktionieren.
            action = request.get("action", "polish")

            if action == "unload":
                frei = self._auf_mlx(self.unload_models)
                response = {"ok": True, "result": "", "freed_gb": round(frei, 2)}
            elif action == "warmup":
                # Zwei Auftraege statt einem: kommt waehrend des Whisper-Ladens eine
                # Transkription, reiht sie sich vor dem Sprachmodell ein und wartet
                # nicht auf etwas, das sie nicht braucht.
                if request.get("whisper", True):
                    self._auf_mlx(self.warmup, whisper=True, lm=False)
                if request.get("lm", True):
                    self._auf_mlx(self.warmup, whisper=False, lm=True)
                response = {"ok": True, "result": ""}
            elif action == "status":
                response = {"ok": True, "result": "", "loaded": self.models_loaded(),
                            "idle_seconds": round(time.monotonic() - self._last_used),
                            "idle_timeout": self._idle_timeout()}
            elif action == "transcribe":
                text, fehler = self._auf_mlx(self.transcribe, request.get("path", ""))
                if fehler:
                    response = {"result": "", "ok": False, "error": fehler}
                else:
                    response = {"result": text, "ok": True}
            else:
                text = request.get("text", "")
                if not text:
                    response = {"result": "", "ok": True}
                else:
                    result, notice = self._auf_mlx(self.generate, text)
                    response = {"result": result, "ok": True, "notice": notice}

        except Exception as e:
            # Bis hierher landete der Fehler nur in der Antwort. Der Client faellt
            # dann still auf den Subprozess zurueck, und niemand erfaehrt, warum —
            # genau so blieb ein nicht wieder geladenes Modell unentdeckt.
            log(f"Anfrage fehlgeschlagen: {type(e).__name__}: {e}")
            response = {"result": "", "ok": False, "error": f"{type(e).__name__}: {e}"}

        try:
            resp_data = json.dumps(response, ensure_ascii=False).encode("utf-8")
            conn.sendall(struct.pack(">I", len(resp_data)) + resp_data)
        except Exception:
            pass
        finally:
            conn.close()

    def run(self):
        # Alten Socket aufraemen
        if os.path.exists(SOCKET_PATH):
            os.remove(SOCKET_PATH)

        # Bewusst *nicht* hier laden. Frueher hielt der Server ab der Anmeldung
        # 2,26 GB, auch wenn nie diktiert wurde — der Untaetigkeits-Timer haette erst
        # nach zehn Minuten aufgeraeumt. generate() und transcribe() laden selbst
        # nach; das erste Diktat kostet dadurch 2,1 s mehr, jedes weitere nichts.

        # PID schreiben
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

        threading.Thread(target=self._idle_watchdog, daemon=True).start()

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(SOCKET_PATH)
        server.listen(4)

        try:
            while True:
                conn, _ = server.accept()
                thread = threading.Thread(target=self.handle_client, args=(conn,), daemon=True)
                thread.start()
        except KeyboardInterrupt:
            pass
        finally:
            server.close()
            if os.path.exists(SOCKET_PATH):
                os.remove(SOCKET_PATH)
            if os.path.exists(PID_FILE):
                os.remove(PID_FILE)


def _entfernen(*pfade):
    """Loescht Dateien, die auch schon weg sein duerfen.

    exists() und remove() sind zwei Schritte, und dazwischen passt der Server:
    er raeumt Socket und PID-Datei in seinem eigenen `finally` weg. Der
    FileNotFoundError daraus ist bis hierher aus stop_server() herausgeflogen —
    mitten im Beenden, wo er den Rest des Aufraeumens verschluckt hat.
    """
    for pfad in pfade:
        try:
            os.remove(pfad)
        except OSError:
            pass


def is_running():
    """Prueft ob der LLM-Server laeuft."""
    if not os.path.exists(PID_FILE):
        return False
    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        # Prozess existiert nicht mehr — aufraemen
        _entfernen(PID_FILE, SOCKET_PATH)
        return False


def stop_server():
    """Stoppt den LLM-Server."""
    import signal

    if not os.path.exists(PID_FILE):
        return
    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    _entfernen(PID_FILE, SOCKET_PATH)


if __name__ == "__main__":
    LLMServer().run()
