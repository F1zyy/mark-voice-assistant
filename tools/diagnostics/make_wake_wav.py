"""Тестовый WAV со словом «Марк» для проверки детектора на телефоне."""


def main() -> None:
    import wave
    from pathlib import Path

    from piper_tts import PiperVoice

    from mark.core import piper_data_dir

    from mark.paths import ROOT as root, diagnostic_file
    voice = PiperVoice.load(
        str(root / "models" / "ru_RU-irina-medium.onnx"),
        espeak_data_dir=str(piper_data_dir()),
    )
    out = diagnostic_file("mark_wake.wav", output=True)
    with wave.open(str(out), "wb") as wav_file:
        voice.synthesize_wav("Марк", wav_file)
    print(out)


if __name__ == "__main__":
    main()
