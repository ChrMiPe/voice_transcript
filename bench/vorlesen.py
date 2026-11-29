"""Vorlese-Set aufnehmen: zeigt Satz für Satz an, du liest vor, Enter stoppt.

Aus dem Repo-Wurzelverzeichnis starten (nutzt die Umgebung der App, dort liegt
die Aufnahme über AVFoundation):

    uv run python bench/vorlesen.py

Legt je Satz bench/testset/vorlesen/NN.wav (16 kHz Mono, wie in der App) und
NN.txt (der Satz als Referenz) ab. Schon vorhandene Aufnahmen werden
übersprungen — abbrechen und später weitermachen geht also.

Beim ersten Start fragt macOS, ob das Terminal das Mikrofon benutzen darf.
"""
import os
import shutil
import sys

HIER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HIER), "src"))

from voice_transcript.recorder import Recorder  # noqa: E402

SAETZE = os.path.join(HIER, "saetze_vorlesen.txt")
ZIEL = os.path.join(HIER, "testset", "vorlesen")


def saetze():
    with open(SAETZE, encoding="utf-8") as f:
        return [z.strip() for z in f if z.strip() and not z.lstrip().startswith("#")]


def aufnehmen(ziel_wav):
    """Eine Aufnahme bis Enter. Rueckgabe: True, wenn sie lang genug war."""
    rec = Recorder()
    fehler = rec.start()
    if fehler:
        print(f"   ✗ {fehler}")
        rec.cleanup()
        return False
    input("   ● Aufnahme läuft — vorlesen, dann Enter ")
    rec.stop()
    if not rec.has_audio():
        print("   ✗ zu kurz, bitte noch einmal")
        rec.cleanup()
        return False
    shutil.move(rec.path, ziel_wav)
    return True


def main():
    os.makedirs(ZIEL, exist_ok=True)
    alle = saetze()
    print(f"\n{len(alle)} Sätze. Enter startet die Aufnahme, Enter stoppt.")
    print("Eingaben vor dem Start: s = überspringen, q = beenden.\n")

    for i, satz in enumerate(alle, 1):
        stamm = os.path.join(ZIEL, f"{i:02d}")
        if os.path.exists(stamm + ".wav"):
            continue
        print(f"── {i}/{len(alle)} " + "─" * 50)
        print(f"\n   {satz}\n")
        while True:
            eingabe = input("   Enter = Aufnahme starten  ").strip().lower()
            if eingabe == "q":
                print("Bis später — vorhandene Aufnahmen bleiben.")
                return
            if eingabe == "s":
                break
            if aufnehmen(stamm + ".wav"):
                with open(stamm + ".txt", "w", encoding="utf-8") as f:
                    f.write(satz + "\n")
                print("   ✓ gespeichert\n")
                break

    fertig = len([n for n in os.listdir(ZIEL) if n.endswith(".wav")])
    print(f"\nFertig: {fertig} Aufnahmen in {ZIEL}")


if __name__ == "__main__":
    main()
