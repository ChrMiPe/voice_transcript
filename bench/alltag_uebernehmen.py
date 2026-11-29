"""Alltagsaufnahmen aus der App in den Prüfstand übernehmen.

Voraussetzung: In der App ist „Einstellungen → Aufnahmen für Modellvergleich
behalten" an. Dann legt sie je Diktat <zeit>.wav und <zeit>.roh.txt in
~/Library/Application Support/VoiceTranscript/aufnahmen/ ab.

Zählen darf nur, was du korrigiert hast: .roh.txt öffnen, Fehler verbessern, als
<zeit>.txt daneben speichern. Dieses Skript kopiert genau die Paare mit .txt nach
bench/testset/alltag/. Achtung: die Rohfassung stammt von Whisper — übersehene
Fehler darin bevorzugen Whisper im Vergleich. Lieber einmal mehr hinhören.

    uv run python bench/alltag_uebernehmen.py
"""
import os
import shutil

QUELLE = os.path.expanduser("~/Library/Application Support/VoiceTranscript/aufnahmen")
ZIEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testset", "alltag")


def main():
    if not os.path.isdir(QUELLE):
        print(f"Noch keine Aufnahmen in {QUELLE} — Einstellung in der App einschalten.")
        return
    os.makedirs(ZIEL, exist_ok=True)
    neu, offen = 0, []
    for name in sorted(os.listdir(QUELLE)):
        if not name.endswith(".wav"):
            continue
        stamm = name[:-4]
        referenz = os.path.join(QUELLE, stamm + ".txt")
        if not os.path.exists(referenz):
            offen.append(stamm)
            continue
        if not os.path.exists(os.path.join(ZIEL, name)):
            shutil.copy2(os.path.join(QUELLE, name), ZIEL)
            shutil.copy2(referenz, ZIEL)
            neu += 1
    print(f"{neu} neu übernommen nach {ZIEL}")
    if offen:
        print(f"{len(offen)} noch ohne korrigierte .txt, z. B. {offen[0]}.roh.txt")


if __name__ == "__main__":
    main()
