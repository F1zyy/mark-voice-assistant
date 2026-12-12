"""Создать образцы мужских голосов: обычный и «начитанный» вариант."""

import wave
from pathlib import Path

from piper_tts import PiperVoice
from piper_tts.config import SynthesisConfig

from jarvis_core import piper_data_dir

root = Path(__file__).resolve().parent
voices_dir = root / "models" / "voices"
samples_dir = voices_dir / "samples"
samples_dir.mkdir(parents=True, exist_ok=True)

text = "Марк на связи. Я готов помочь. Что нужно сделать?"
styles = {
    "plain": SynthesisConfig(),
    "read": SynthesisConfig(
        length_scale=1.15,
        noise_scale=0.5,
        noise_w_scale=0.6,
        sentence_silence=0.2,
    ),
}

for name in ("denis", "dmitri", "ruslan"):
    model = voices_dir / f"ru_RU-{name}-medium.onnx"
    voice = PiperVoice.load(str(model), espeak_data_dir=str(piper_data_dir()))
    for style, config in styles.items():
        out = samples_dir / f"sample_{name}_{style}.wav"
        with wave.open(str(out), "wb") as wav_file:
            voice.synthesize_wav(text, wav_file, syn_config=config)
        print(out)
