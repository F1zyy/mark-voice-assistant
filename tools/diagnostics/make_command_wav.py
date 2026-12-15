"""Создать WAV с тестовой голосовой командой: make_command_wav.py "Марк, открой блокнот"."""


def main() -> None:
    import sys
    import wave
    from pathlib import Path

    from piper_tts import PiperVoice

    from mark.core import Config, piper_data_dir

    from mark.paths import ROOT as root, diagnostic_file
    cfg = Config.load()
    text = sys.argv[1] if len(sys.argv) > 1 else "Марк, открой блокнот"
    voice = PiperVoice.load(cfg["piper_model"], espeak_data_dir=str(piper_data_dir()))
    out = diagnostic_file("test_command.wav", output=True)
    with wave.open(str(out), "wb") as wav_file:
        voice.synthesize_wav(text, wav_file)
    print(out)


if __name__ == "__main__":
    main()
