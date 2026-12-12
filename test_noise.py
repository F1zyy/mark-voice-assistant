"""Сравнить распознавание шумного WAV до и после шумоподавления."""

import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_utils import NoiseSuppressor, StreamingVAD
from jarvis_core import Config, Transcriber

root = Path(__file__).resolve().parent
cfg = Config.load()
audio, sr = sf.read(str(root / "models" / "test_noisy.wav"), dtype="float32")

suppressor = NoiseSuppressor(sample_rate=sr)
suppressor.update_noise(audio)
cleaned = suppressor.process(audio)

vad = StreamingVAD(float(cfg.get("vad_threshold", 0.5)))
chunks = [cleaned[i : i + 1600] for i in range(0, len(cleaned), 1600)]
speech = [vad.is_speech(chunk) for chunk in chunks]
print(f"VAD: речевых кусков {sum(speech)} из {len(speech)}")

transcriber = Transcriber(cfg)
for label, data in (("Шумный", audio), ("Очищенный", cleaned)):
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = tmp.name
    sf.write(path, data, sr)
    try:
        print(f"{label}: {transcriber.transcribe(path)!r}")
    finally:
        Path(path).unlink(missing_ok=True)
