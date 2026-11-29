"""Ein Adapter pro Spracherkennung, alle mit derselben Schnittstelle.

    engine = ENGINES["whisper-turbo-glossar"]()
    engine.load()
    engine.transcribe("datei.wav", context_terms=["Kubernetes", ...])
    # -> {"text": ..., "seconds": ...}
    # Streaming-Engines zusaetzlich: first_text_s, final_latency_s, busy_s

`context_terms` bekommt nur, wer `context = True` hat (run.py/worker.py
entscheiden das). Jeder Adapter setzt die Begriffe so um, wie es sein Modell
vorsieht — siehe `context_support`.
"""
import math
import sys
import time
import wave
from pathlib import Path

import numpy as np

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent
SAMPLE_RATE = 16000
LANGUAGE = "de"


# ─── Hilfen ───

def load_audio(path):
    """Mono float32 bei 16 kHz. 16-bit-WAV direkt, alles andere ueber mlx-audio."""
    try:
        with wave.open(str(path)) as w:
            if w.getframerate() == SAMPLE_RATE and w.getnchannels() == 1 and w.getsampwidth() == 2:
                raw = w.readframes(w.getnframes())
                return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    except wave.Error:
        pass
    from mlx_audio.audio_io import read

    audio, _ = read(str(path), dtype="float32", sample_rate=SAMPLE_RATE, nchannels=1)
    return np.asarray(audio, dtype=np.float32).reshape(-1)


def _app_modules():
    """Die App-Module importierbar machen, ohne dass sie ins App-Log schreiben."""
    src = str(REPO_ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    import voice_transcript.glossary as glossary
    import voice_transcript.llm_server as llm_server

    stumm = lambda message: None  # noqa: E731 — Pruefstand-Laeufe gehoeren nicht ins app.log
    glossary.log = stumm
    llm_server.log = stumm
    return glossary, llm_server


def whisper_prompt(terms):
    """Exakt der initial_prompt der App: dieselbe Auswahl und Reihenfolge
    (markierte zuerst, dann reihum), max. 700 Zeichen.

    `terms` bleibt nur fuer die Schnittstelle: die App baut den Hinweis aus ihrem
    Glossar, nicht aus einer flachen Liste — und genau das soll hier gemessen werden.
    """
    glossary, _ = _app_modules()
    return glossary.whisper_prompt() or None


def glossary_terms():
    """(Begriffe, Quelle): App-Glossar, sonst config/glossary.json im Repo."""
    import json

    kandidaten = [
        Path.home() / "Library" / "Application Support" / "VoiceTranscript" / "glossary.json",
        REPO_ROOT / "config" / "glossary.json",
    ]
    for pfad in kandidaten:
        try:
            daten = json.loads(pfad.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # Ueber den Leser der App: altes Listenformat und Kategorien. Vorher kam
        # beim Kategorien-Format eine leere Liste heraus — und Whisper lief im
        # Pruefstand stumm ohne Hinweis.
        glossary, _ = _app_modules()
        terms = glossary.terms_of(glossary.normalize_glossary(daten))
        if terms:
            return terms, str(pfad)
    return [], None


def _max_tokens(audio_seconds, per_second=12, minimum=256):
    # Deutsch: ~2,5 Woerter/s, ~5 Tokens/s. Grosszuegig, damit nichts abgeschnitten wird —
    # Wiederholungsschleifen laufen dann aber auch entsprechend lange.
    return max(minimum, int(audio_seconds * per_second) + 64)


class Engine:
    key = ""
    hf_id = ""
    family = ""
    streaming = False
    context = False          # bekommt diese Variante die Glossarbegriffe?
    context_support = ""     # wie das Modell Kontext annimmt (fuer den Bericht)
    big = False              # vor dem Laden die Modelle des App-Servers freigeben
    default = True           # Teil von --engines default

    def load(self):
        raise NotImplementedError

    def transcribe(self, wav_path, context_terms=None):
        raise NotImplementedError

    def info(self):
        return {
            "key": self.key,
            "hf_id": self.hf_id,
            "family": self.family,
            "streaming": self.streaming,
            "context": self.context,
            "context_support": self.context_support,
        }


# ─── Whisper (mlx-whisper, wie die App) ───

class _Whisper(Engine):
    family = "whisper"
    app_filter = False
    context_support = "ja: initial_prompt (Vokabelliste, App-Format, max. 700 Zeichen)"

    def load(self):
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        ModelHolder.get_model(self.hf_id, mx.float16)  # laedt und evaluiert die Gewichte

    def transcribe(self, wav_path, context_terms=None):
        import mlx_whisper

        audio = load_audio(wav_path)
        prompt = whisper_prompt(context_terms) if context_terms else None
        t0 = time.perf_counter()
        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.hf_id,
            language=LANGUAGE,
            fp16=True,
            initial_prompt=prompt,
        )
        seconds = time.perf_counter() - t0
        raw = (result.get("text") or "").strip()
        out = {"text": raw, "seconds": seconds, "prompt": prompt}
        if self.app_filter:
            _, llm_server = _app_modules()
            out["text"] = llm_server.drop_invented_ending(result, audio, SAMPLE_RATE)
            out["text_raw"] = raw
        return out


class WhisperTurbo(_Whisper):
    key = "whisper-turbo"
    hf_id = "mlx-community/whisper-large-v3-turbo"


class WhisperTurboGlossar(WhisperTurbo):
    key = "whisper-turbo-glossar"
    context = True


class WhisperTurboApp(WhisperTurboGlossar):
    """Wie die App heute: Glossar-Prompt plus drop_invented_ending() aus llm_server.py."""
    key = "whisper-turbo-app"
    app_filter = True


class WhisperLargeV3Glossar(_Whisper):
    key = "whisper-large-v3-glossar"
    hf_id = "mlx-community/whisper-large-v3-mlx"
    context = True


# ─── Voxtral Mini 3B (mlx-audio) ───

def _remap_mlx_voxtral(weights):
    """Gewichtsnamen im mlx-voxtral-Layout auf das von mlx-audio umschreiben. Sonst unveraendert."""
    if not any(k.startswith("language_model.layers.") for k in weights):
        return weights
    out = {}
    for key, value in weights.items():
        if key.startswith("embed_tokens."):
            continue  # Doppel von language_model.embed_tokens
        if key.startswith("lm_head."):
            key = "language_model." + key
        elif key.startswith(("language_model.embed_tokens.", "language_model.layers.", "language_model.norm.")):
            key = "language_model.model." + key[len("language_model."):]
        out[key] = value
    return out


class Voxtral3B(Engine):
    key = "voxtral-3b"
    family = "voxtral"
    # 4-bit-Sprachmodell, Audio-Encoder in bf16 (3,8 GB). Alternativen:
    # aufklarer/Voxtral-Mini-3B-2507-MLX-8bit (5,6 GB), mlx-community/Voxtral-Mini-3B-2507-bf16 (9,4 GB).
    hf_id = "efficient-speech/Voxtral-Mini-3B-2507-MLX-INT4"
    context_support = (
        "nein im Transkriptionsmodus (Prompt ist fest: [AUDIO] lang:de [TRANSCRIBE]); "
        "nur der Chat-Modus nimmt Text, den mlx-audio fuer Voxtral nicht anbietet"
    )

    def load(self):
        from mlx_audio.stt import load
        from mlx_audio.stt.models.voxtral import voxtral as vx

        # Der INT4-Build stammt aus mlx-voxtral und benennt das Sprachmodell anders
        # (language_model.layers.* statt language_model.model.layers.*, lm_head oben).
        # Nur fuer diesen Ladevorgang umbenennen; strict=True prueft, dass alles ankommt.
        original = vx.Model.sanitize

        def sanitize(model, weights):
            return original(model, _remap_mlx_voxtral(weights))

        vx.Model.sanitize = sanitize
        try:
            self.model = load(self.hf_id, strict=True)
        finally:
            vx.Model.sanitize = original

    def transcribe(self, wav_path, context_terms=None):
        seconds_audio = len(load_audio(wav_path)) / SAMPLE_RATE
        t0 = time.perf_counter()
        result = self.model.generate(
            str(wav_path), language=LANGUAGE, max_tokens=_max_tokens(seconds_audio)
        )
        return {"text": (result.text or "").strip(), "seconds": time.perf_counter() - t0}


class Voxtral3B8bit(Voxtral3B):
    """Gegenprobe zum INT4-Build (Sprachmodell + Projektor 8 bit, Encoder bf16, 5,6 GB).

    Liegt schon im mlx-audio-Layout vor (das Umbenennen in load() greift nicht).
    Nicht im Standardlauf und noch nicht heruntergeladen/getestet.
    """
    key = "voxtral-3b-8bit"
    hf_id = "aufklarer/Voxtral-Mini-3B-2507-MLX-8bit"
    default = False


# ─── Parakeet TDT 0.6B v3 (mlx-audio) ───

class ParakeetV3(Engine):
    key = "parakeet-v3"
    family = "parakeet"
    hf_id = "mlx-community/parakeet-tdt-0.6b-v3"
    context_support = "nein (TDT-Transducer ohne Prompt; Sprache wird automatisch erkannt)"

    def load(self):
        from mlx_audio.stt import load

        self.model = load(self.hf_id)

    def transcribe(self, wav_path, context_terms=None):
        t0 = time.perf_counter()
        result = self.model.generate(str(wav_path))
        return {"text": (result.text or "").strip(), "seconds": time.perf_counter() - t0}


# ─── Nemotron 3.5 Transcribe 30B-A4B ───

NEMOTRON_DEFAULT_PROMPT = (
    "Audio transcription. Language: as spoken. Wording: verbatim, including fillers and "
    "repetitions. Formatting: punctuation and capitalization. Output: transcript only."
)


def nemotron_context_prompt(terms):
    """NVIDIAs Vorlage aus der Model Card („Contextual ASR"), Begriffe im User-Turn."""
    return f"Transcribe with punctuation and capitalization. Context terms: {', '.join(terms)}."


class NemotronReap64(Engine):
    """mchen04s REAP-64-Build (64 von 128 Experten, gemischt 4/8 bit, 12,1 GB).

    mlx-audio laedt ihn nicht (eigenes Config-/Gewichtsformat, beschnittene Experten),
    deshalb laeuft er ueber den Inferenzcode, der im Repo liegt (nemotron_mlx/,
    nur mlx, mlx-lm und numpy). Der Prompt wird hier selbst tokenisiert, damit die
    Kontextbegriffe in den User-Turn koennen; ohne Kontext ist er tokengenau der
    Standard-Prompt des Builds.

    Nicht im Standardlauf: der Build rutscht im Deutschen ins Englische (mit
    englischen Daten beschnitten), und sein Code kommt ungepinnt aus einem fremden
    Repo — er laeuft nur noch auf ausdruecklichen Aufruf (--engines nemotron-30b).
    """
    key = "nemotron-30b"
    default = False
    family = "nemotron-transcribe"
    hf_id = "mchen04/Nemotron-3.5-Transcribe-30B-A4B-REAP64-mixed4bit-MLX"
    big = True
    context_support = (
        "ja: Text im User-Turn neben dem Audio — NVIDIA-Vorlage "
        "'Transcribe with punctuation and capitalization. Context terms: <Begriffe>.'"
    )

    def load(self):
        from huggingface_hub import snapshot_download
        from tokenizers import Tokenizer

        path = Path(snapshot_download(self.hf_id, allow_patterns=[
            "*.json", "*.jinja", "model-*.safetensors", "nemotron_mlx/*.py", "transcribe.py",
            "LICENSE", "NOTICE.md", "README.md",
        ]))
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
        from nemotron_mlx import model as nm

        self._nm = nm
        self.model = nm.load(path)
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self._split_prefix()

    def _split_prefix(self):
        """PREFIX = Kopf + Standard-Prompt + Rest. Den Prompt-Teil finden, um ihn austauschen zu koennen."""
        prefix = list(self._nm.PREFIX)
        prompt = self.tokenizer.encode(NEMOTRON_DEFAULT_PROMPT, add_special_tokens=False).ids
        for i in range(len(prefix) - len(prompt) + 1):
            if prefix[i:i + len(prompt)] == prompt:
                self._head, self._tail = prefix[:i], prefix[i + len(prompt):]
                return
        raise RuntimeError("Standard-Prompt nicht im PREFIX des Builds gefunden")

    def prompt_tokens(self, context_terms):
        if not context_terms:
            return list(self._nm.PREFIX)
        text = nemotron_context_prompt(context_terms)
        return self._head + self.tokenizer.encode(text, add_special_tokens=False).ids + self._tail

    def transcribe(self, wav_path, context_terms=None):
        import mlx.core as mx

        audio = load_audio(wav_path)
        prefix = self.prompt_tokens(context_terms)
        t0 = time.perf_counter()
        feats, valid = self.model.features(audio)
        states = self.model.audio_states(feats, valid)
        emb = self.model.language_model.embeddings
        embeds = mx.concatenate(
            [emb(mx.array(prefix)[None]), states, emb(mx.array(self._nm.SUFFIX)[None])], axis=1
        )
        limit = _max_tokens(len(audio) / SAMPLE_RATE, minimum=512)
        tokens = self.model.decode(embeds, limit)
        text = self.tokenizer.decode(tokens, skip_special_tokens=True)
        return {
            "text": text.strip(),
            "seconds": time.perf_counter() - t0,
            "tokens": len(tokens),
            "truncated": len(tokens) >= limit,
            "prompt": self.tokenizer.decode(prefix, skip_special_tokens=False),
        }


class NemotronReap64Kontext(NemotronReap64):
    key = "nemotron-30b-kontext"
    context = True


class NemotronNativ4bit(Engine):
    """Offizieller mlx-audio-Weg (nativ-community, 19,3 GB) — passt nicht in ~13 GB, nur auf Wunsch."""
    key = "nemotron-30b-nativ4bit"
    family = "nemotron-transcribe"
    hf_id = "nativ-community/Nemotron-3.5-Transcribe-30B-A4B-EA-4bit"
    big = True
    default = False
    context = True
    context_support = "ja: generate(hotwords=[...]) -> 'Contextual vocabulary: ...' im Prompt (mlx-audio)"

    def load(self):
        from mlx_audio.stt import load

        self.model = load(self.hf_id, strict=True)

    def transcribe(self, wav_path, context_terms=None):
        t0 = time.perf_counter()
        result = self.model.generate(str(wav_path), hotwords=context_terms or None)
        return {"text": (result.text or "").strip(), "seconds": time.perf_counter() - t0}


# ─── Streaming: in simulierter Echtzeit ───

class _Streaming(Engine):
    streaming = True
    chunk_ms = 80                 # so kaeme Audio aus einem Mikrofonpuffer
    max_decode_tokens = 16
    drain_timeout_s = 60.0

    def _session(self):
        raise NotImplementedError

    def transcribe(self, wav_path, context_terms=None):
        """Audio im Takt der Uhr einspeisen, dazwischen step() aufrufen.

        Kommt step() nicht hinterher, wird beim naechsten Mal alles nachgereicht,
        was inzwischen „aufgenommen" wurde — wie bei einem echten Mikrofon.
        first_text_s: ab Beginn des Streams bis zum ersten nicht-leeren Text.
        final_latency_s: vom letzten Audio-Chunk bis zum fertigen Text.
        busy_s: Summe der step()-Zeiten, also die tatsaechliche Rechenlast.
        """
        audio = load_audio(wav_path)
        chunk = int(SAMPLE_RATE * self.chunk_ms / 1000)
        n_chunks = max(1, math.ceil(len(audio) / chunk))
        chunk_s = chunk / SAMPLE_RATE
        session = self._session()

        parts, busy, first, last_fed = [], 0.0, None, None
        fed = 0
        t0 = time.perf_counter()
        while not session.done:
            now = time.perf_counter() - t0
            while fed < n_chunks and (fed + 1) * chunk_s <= now:
                session.feed(audio[fed * chunk:(fed + 1) * chunk])
                fed += 1
                if fed == n_chunks:
                    session.close()
                    last_fed = time.perf_counter() - t0
            s0 = time.perf_counter()
            deltas = session.step(max_decode_tokens=self.max_decode_tokens)
            busy += time.perf_counter() - s0
            if deltas:
                parts.extend(deltas)
                if first is None and "".join(parts).strip():
                    first = time.perf_counter() - t0
            elif fed < n_chunks:
                warten = (fed + 1) * chunk_s - (time.perf_counter() - t0)
                if warten > 0:
                    time.sleep(min(warten, 0.01))
            if last_fed is not None and time.perf_counter() - t0 - last_fed > self.drain_timeout_s:
                break
        end = time.perf_counter() - t0
        return {
            "text": "".join(parts).strip(),
            "seconds": end,
            "first_text_s": first,
            "final_latency_s": end - last_fed if last_fed is not None else None,
            "busy_s": busy,
            "chunk_ms": self.chunk_ms,
        }


class VoxtralRealtime(_Streaming):
    key = "voxtral-realtime"
    family = "voxtral-realtime"
    hf_id = "mlx-community/Voxtral-Mini-4B-Realtime-2602-4bit"
    delay_ms = 480  # Mistrals Standard; 2400 ms naehert sich der Offline-Qualitaet
    context_support = (
        "nein (Prompt ist nur BOS + Streaming-Pads; keine Sprach- oder Textvorgabe, Sprache automatisch)"
    )

    def load(self):
        from mlx_audio.stt import load

        self.model = load(self.hf_id)

    def _session(self):
        return self.model.create_streaming_session(transcription_delay_ms=self.delay_ms)


class NemotronStreaming(_Streaming):
    key = "nemotron-streaming"
    family = "nemotron-asr-streaming"
    hf_id = "mlx-community/nemotron-3.5-asr-streaming-0.6b"
    delay_ms = 560   # 80/320/560/1120 ms moeglich; 1120 ist die Offline-Genauigkeit
    language = "de-DE"
    context_support = "nein (RNN-T; nur ein Sprach-Prompt, hier de-DE)"

    def load(self):
        from mlx_audio.stt import load

        self.model = load(self.hf_id)

    def _session(self):
        return self.model.create_streaming_session(
            language=self.language, transcription_delay_ms=self.delay_ms
        )


ENGINES = {
    cls.key: cls
    for cls in [
        WhisperTurbo,
        WhisperTurboGlossar,
        WhisperTurboApp,
        WhisperLargeV3Glossar,
        Voxtral3B,
        Voxtral3B8bit,
        ParakeetV3,
        NemotronReap64,
        NemotronReap64Kontext,
        NemotronNativ4bit,
        VoxtralRealtime,
        NemotronStreaming,
    ]
}
