"""Сравнить варианты шумоподавления на тестовом WAV."""

import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from audio_utils import NoiseSuppressor, denoise_gtcrn, trim_speech
from jarvis_core import Config, Transcriber

root = Path(__file__).resolve().parent
source = root / "models" / (sys.argv[1] if len(sys.argv) > 1 else "test_noisy.wav")
audio, sr = sf.read(str(source), dtype="float32")
cfg = Config.load()

variants = {"сырой": audio}
trimmed = trim_speech(audio, sr)
variants["VAD-обрезка"] = trimmed
suppressor = NoiseSuppressor(level=cfg.get("denoise_level", "light"))
suppressor.update_noise(audio)
variants["спектральный"] = suppressor.process(trimmed)
gtcrn = denoise_gtcrn(audio, sr)
if gtcrn is not None:
    variants["GTCRN"] = trim_speech(gtcrn, sr)

transcriber = Transcriber(cfg)
for label, data in variants.items():
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = tmp.name
    sf.write(path, data, sr)
    try:
        print(f"{label}: {transcriber.transcribe(path)!r}")
    finally:
        Path(path).unlink(missing_ok=True)
