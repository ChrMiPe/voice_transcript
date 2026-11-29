block_cipher = None

a = Analysis(
    ["src/voice_transcript/menubar.py"],
    pathex=["src"],
    binaries=[],
    datas=[("assets", "assets")],
    hiddenimports=[
        "voice_transcript",
        "voice_transcript.menubar",
        "voice_transcript.main",
        "voice_transcript.llm",
        "voice_transcript.cleanup",
        "voice_transcript.shortcuts",
        "voice_transcript.notify",
        "voice_transcript.config",
        "voice_transcript.hotkey",
        "voice_transcript.llm_server",
        "voice_transcript.permissions",
        "voice_transcript.panel",
        "voice_transcript.pill",
        "voice_transcript.glossary",
        "voice_transcript.glossary_window",
        "voice_transcript.asr",
        "voice_transcript.recorder",
        "voice_transcript.applog",
        "rumps",
        "AppKit",
        "AVFoundation",
        "Cocoa",
        "Foundation",
        "objc",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "matplotlib", "PIL", "scipy", "pandas",
        "mlx", "mlx_lm", "mlx_whisper", "transformers", "tokenizers", "torch",
        "numpy", "numba", "tiktoken", "scipy",
        "safetensors", "sentencepiece", "huggingface_hub",
    ],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Voice Transcript",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Voice Transcript",
)

app = BUNDLE(
    coll,
    name="Voice Transcript.app",
    icon="icon.icns",
    bundle_identifier="com.voicetranscript.app",
    info_plist={
        "CFBundleName": "Voice Transcript",
        "CFBundleDisplayName": "Voice Transcript",
        "CFBundleVersion": "0.1.0",
        "CFBundleShortVersionString": "0.1.0",
        "LSUIElement": True,
        "NSMicrophoneUsageDescription": "Voice Transcript benoetigt Mikrofon-Zugriff fuer Spracherkennung.",
        # yap laeuft als Kindprozess, macOS rechnet dessen Zugriffe aber dieser
        # App zu — die Beschreibungen muessen deshalb hier stehen.
        "NSSpeechRecognitionUsageDescription": "Voice Transcript wandelt deine Sprache lokal in Text um.",
        # Ohne diesen Schluessel lehnt macOS den AppleEvent an System Events ab,
        # mit dem der fertige Text am Cursor eingefuegt wird.
        "NSAppleEventsUsageDescription": "Voice Transcript fuegt den diktierten Text am Cursor ein.",
    },
)
