"""Тестовый WAV со словом «Марк» для проверки детектора на телефоне."""

import wave
from pathlib import Path

from piper_tts import PiperVoice

from jarvis_core import piper_data_dir

root = Path(__file__).resolve().parent
voice = PiperVoice.load(
    str(root / "models" / "ru_RU-irina-medium.onnx"),
    espeak_data_dir=str(piper_data_dir()),
)
out = root / "models" / "mark_wake.wav"
with wave.open(str(out), "wb") as wav_file:
    voice.synthesize_wav("Марк", wav_file)
print(out)
