"""Создать образцы мужских голосов: обычный и «начитанный» вариант."""


def main() -> None:
    import wave
    from pathlib import Path

    from piper_tts import PiperVoice
    from piper_tts.config import SynthesisConfig

    from mark.core import piper_data_dir

    from mark.paths import ROOT as root, diagnostic_file
    voices_dir = root / "models" / "voices"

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
            out = diagnostic_file(f"sample_{name}_{style}.wav", output=True)
            with wave.open(str(out), "wb") as wav_file:
                voice.synthesize_wav(text, wav_file, syn_config=config)
            print(out)


if __name__ == "__main__":
    main()
