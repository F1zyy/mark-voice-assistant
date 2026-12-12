"""Создать тестовый WAV с шумом вентилятора из чистого голоса."""

import sys
from pathlib import Path

import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parent
source = sys.argv[2] if len(sys.argv) > 2 else "test_voice.wav"
clean, sr = sf.read(str(root / "models" / source), dtype="float32")
rng = np.random.default_rng(42)
t = np.arange(len(clean)) / sr

hum = (
    0.5 * np.sin(2 * np.pi * 50 * t + 0.3)
    + 0.3 * np.sin(2 * np.pi * 100 * t + 1.1)
    + 0.2 * np.sin(2 * np.pi * 150 * t + 2.0)
)
white = rng.normal(0, 1, len(clean)).astype("float32")
smooth = np.convolve(white, np.ones(80, dtype="float32") / 80, mode="same")
noise = hum + 0.15 * smooth

clean_rms = float(np.sqrt(np.mean(clean**2)))
noise_rms = float(np.sqrt(np.mean(noise**2)))
snr_db = float(sys.argv[1]) if len(sys.argv) > 1 else 8.0
noise *= clean_rms / (noise_rms * 10 ** (snr_db / 20))
mixed = np.clip(clean + noise, -1.0, 1.0).astype("float32")

out = root / "models" / ("test_noisy_" + source)
sf.write(str(out), mixed, sr)
print(f"{out} (SNR {snr_db} дБ)")
