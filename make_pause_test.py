"""WAV: «Марк» -> пауза N с -> команда. Проверка задержки после триггера."""

import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
import soundfile as sf
from piper_tts import PiperVoice

from jarvis_core import piper_data_dir

root = Path(__file__).resolve().parent
voice = PiperVoice.load(
    str(root / "models" / "ru_RU-irina-medium.onnx"),
    espeak_data_dir=str(piper_data_dir()),
)

parts = []
for phrase in ("Марк", "открой настройки"):
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = tmp.name
    with wave.open(path, "wb") as wav_file:
        voice.synthesize_wav(phrase, wav_file)
    audio, sr = sf.read(path, dtype="float32")
    Path(path).unlink(missing_ok=True)
    parts.append(audio)

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 1.5
pause = np.zeros(int(seconds * sr), dtype="float32")
data = np.concatenate([parts[0], pause, parts[1]])
out = root / "models" / (f"test_pause_{seconds:g}s.wav")
sf.write(str(out), data, sr)
print(out)
