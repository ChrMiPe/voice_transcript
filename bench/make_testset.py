"""Erzeugt die kuenstlichen Clips in testset/robust/.

Beide Clips haben eine leere Referenz: jede Ausgabe gilt dort als Halluzination.
Deterministisch (fester Seed), mehrfaches Ausfuehren ueberschreibt mit identischem
Inhalt.

    uv run python make_testset.py
"""
import wave
from pathlib import Path

import numpy as np

RATE = 16000
SECONDS = 8.0
ROBUST = Path(__file__).resolve().parent / "testset" / "robust"


def write_wav(path, samples):
    pcm = np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def pink_noise(n, rms_dbfs, seed):
    """Rosa Rauschen (1/f) mit gegebenem Effektivpegel — klingt eher nach Raum als weisses."""
    rng = np.random.default_rng(seed)
    spektrum = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, d=1.0 / RATE)
    f[0] = f[1]
    spektrum /= np.sqrt(f)
    x = np.fft.irfft(spektrum, n=n)
    x /= np.sqrt(np.mean(x**2))
    return x * 10 ** (rms_dbfs / 20.0)


def main():
    ROBUST.mkdir(parents=True, exist_ok=True)
    n = int(RATE * SECONDS)
    clips = {
        "stille_8s": np.zeros(n),
        # -50 dBFS RMS: deutlich hoerbares, aber leises Grundrauschen (Luefter, Raum).
        "rauschen_8s": pink_noise(n, rms_dbfs=-50.0, seed=20261129),
    }
    for name, samples in clips.items():
        write_wav(ROBUST / f"{name}.wav", samples)
        (ROBUST / f"{name}.txt").write_text("", encoding="utf-8")
        print(f"{ROBUST / name}.wav  ({SECONDS:.0f} s)")


if __name__ == "__main__":
    main()
