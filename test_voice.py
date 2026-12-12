"""Проверка синтеза речи: создаёт models/test_voice.wav."""

import json
import wave
from pathlib import Path

try:
    from piper_tts import PiperVoice
except ImportError:
    from piper import PiperVoice

from jarvis_core import Config, Speaker, piper_data_dir
from piper_tts.config import SynthesisConfig

root = Path(__file__).resolve().parent
cfg = Config.load()
voice = PiperVoice.load(cfg["piper_model"], espeak_data_dir=str(piper_data_dir()))
syn = SynthesisConfig(
    length_scale=float(cfg.get("piper_length_scale", 1.05)),
    noise_scale=float(cfg.get("piper_noise_scale", 0.5)),
    noise_w_scale=float(cfg.get("piper_noise_w_scale", 0.6)),
    sentence_silence=float(cfg.get("piper_sentence_silence", 0.0)),
)
out = root / "models" / "test_voice.wav"
with wave.open(str(out), "wb") as wav_file:
    if hasattr(voice, "synthesize_wav"):
        phrase = Speaker(cfg)._with_title("Привет, я Марк. Готов к работе.")
        voice.synthesize_wav(phrase, wav_file, syn_config=syn)
    else:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(voice.config.sample_rate)
        voice.synthesize("Привет, я Марк. Готов к работе.", wav_file)
print(f"OK: {out}")
