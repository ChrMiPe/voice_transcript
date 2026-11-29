"""Mikrofonaufnahme in eine WAV-Datei.

Braucht die Whisper-Engine: `yap` nimmt selbst auf, Whisper will ein fertiges
Audio. AVAudioRecorder schreibt direkt in eine Datei — deutlich weniger Code als
ein AVAudioEngine-Tap, und keine Python-Aufrufe aus dem Audio-Thread.

Laeuft auch ohne NSApp-Run-Loop (geprueft), der CLI-Pfad ueber
`python -m voice_transcript` funktioniert also genauso wie die Menueleisten-App.

Bewusst ohne numpy: dieses Modul laeuft *in* der App, und das Bundle soll klein
bleiben. Die Samples liest der LLM-Server aus der Datei — dort liegt Whisper.
"""
import os
import tempfile

from voice_transcript.applog import log
from voice_transcript.config import MIN_AUDIO_BYTES, RECORDINGS_DIR

# Whisper erwartet 16 kHz Mono — direkt so aufnehmen erspart das Umrechnen.
SAMPLE_RATE = 16000
_FORMAT_LINEAR_PCM = 1819304813  # 'lpcm' als FourCC


def _settings():
    from AVFoundation import (
        AVFormatIDKey,
        AVLinearPCMBitDepthKey,
        AVLinearPCMIsFloatKey,
        AVNumberOfChannelsKey,
        AVSampleRateKey,
    )

    return {
        AVFormatIDKey: _FORMAT_LINEAR_PCM,
        AVSampleRateKey: float(SAMPLE_RATE),
        AVNumberOfChannelsKey: 1,
        AVLinearPCMBitDepthKey: 16,
        AVLinearPCMIsFloatKey: False,
    }


# Unterhalb davon gilt der Pegel als Stille. AVAudioRecorder liefert dBFS von -160
# bis 0; Sprache am eingebauten Mikrofon liegt etwa bei -35 bis -10, das
# Raumrauschen bei -60 bis -50. Mit -50 als Grenze kam leise Sprache nur auf 30 %.
LEVEL_FLOOR_DB = -55.0


def level_from_db(db):
    """dBFS auf 0..1, so dass Sprache den Ausschlag fuellt und Rauschen ruht.

    Linear in dB, nicht in Amplitude: in Amplitude bliebe normale Sprache bei
    wenigen Prozent und die Balken bewegten sich kaum.
    """
    try:
        db = float(db)
    except (TypeError, ValueError):
        return 0.0
    if db != db:  # NaN
        return 0.0
    return max(0.0, min(1.0, (db - LEVEL_FLOOR_DB) / -LEVEL_FLOOR_DB))


class Recorder:
    """Eine Aufnahme in eine temporaere WAV-Datei."""

    def __init__(self):
        handle, self.path = tempfile.mkstemp(prefix="voice_transcript_", suffix=".wav")
        os.close(handle)
        os.remove(self.path)  # AVAudioRecorder legt die Datei selbst an
        self._recorder = None

    def start(self):
        """Startet die Aufnahme. Rueckgabe: None bei Erfolg, sonst Fehlermeldung."""
        try:
            from AVFoundation import AVAudioRecorder
            from Foundation import NSURL
        except ImportError as e:
            return f"AVFoundation fehlt: {e}"

        url = NSURL.fileURLWithPath_(self.path)
        recorder, error = AVAudioRecorder.alloc().initWithURL_settings_error_(
            url, _settings(), None
        )
        if recorder is None:
            return f"Recorder nicht anlegbar: {error}"
        # Fuer den Pegel in Pille und Panel. Kostet nichts Messbares: AVFoundation
        # fuehrt die Werte ohnehin, abgefragt werden sie nur bei offener Anzeige.
        recorder.setMeteringEnabled_(True)
        if not recorder.prepareToRecord():
            return "Recorder nicht vorbereitbar (Mikrofon belegt?)"
        if not recorder.record():
            # Ohne Mikrofon-Berechtigung schlaegt genau das fehl.
            return "Aufnahme nicht startbar — Mikrofon-Zugriff pruefen"

        self._recorder = recorder
        return None

    @property
    def is_recording(self):
        return self._recorder is not None and bool(self._recorder.isRecording())

    def level(self):
        """Aktueller Pegel zwischen 0 und 1, oder None ohne laufende Aufnahme."""
        rec = self._recorder
        if rec is None:
            return None
        try:
            rec.updateMeters()
            return level_from_db(rec.averagePowerForChannel_(0))
        except Exception:
            return None

    def stop(self):
        if self._recorder is not None:
            self._recorder.stop()
            self._recorder = None

    def has_audio(self):
        """True, wenn die Aufnahme lang genug ist, um transkribiert zu werden.

        Nicht nur "Datei vorhanden": eine sofort gestoppte Aufnahme ergibt eine
        WAV-Datei mit Kopfzeile und ein paar Millisekunden Stille (gemessen 4096
        Bytes). Die haette Whisper *und* danach noch yap beschaeftigt, um am Ende
        „Kein Text erkannt" zu melden.
        """
        try:
            return os.path.getsize(self.path) >= MIN_AUDIO_BYTES
        except OSError:
            return False

    def keep(self, roh_text):
        """Legt die Aufnahme fuer den Modellvergleich ab statt sie zu loeschen.

        <zeit>.wav plus <zeit>.roh.txt mit dem, was die Erkennung daraus machte.
        Die korrigierte Fassung legt man als <zeit>.txt daneben — erst dann zaehlt
        die Aufnahme im Pruefstand (bench/).
        """
        import shutil
        from datetime import datetime

        stempel = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        try:
            os.makedirs(RECORDINGS_DIR, exist_ok=True)
            ziel = os.path.join(RECORDINGS_DIR, f"{stempel}.wav")
            shutil.move(self.path, ziel)
            with open(os.path.join(RECORDINGS_DIR, f"{stempel}.roh.txt"), "w", encoding="utf-8") as f:
                f.write((roh_text or "").strip() + "\n")
        except OSError as e:
            log(f"Aufnahme nicht ablegbar: {e}")
            self.cleanup()

    def cleanup(self):
        try:
            os.remove(self.path)
        except OSError as e:
            log(f"Aufnahme nicht loeschbar: {e}")
