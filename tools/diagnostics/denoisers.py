"""Сравнить варианты шумоподавления на тестовом WAV."""


def main() -> None:
    import sys
    from pathlib import Path

    from mark.audio.processing import NoiseSuppressor, denoise_gtcrn, trim_speech
    from mark.core import Config, Transcriber
    from mark.audio.capture import RATE, read_audio

    from mark.paths import ROOT as root, diagnostic_file
    source = diagnostic_file(sys.argv[1] if len(sys.argv) > 1 else "test_noisy.wav")
    audio = read_audio(source)
    cfg = Config.load()

    variants = {"сырой": audio}
    trimmed = trim_speech(audio, RATE)
    variants["VAD-обрезка"] = trimmed
    suppressor = NoiseSuppressor(level=cfg.get("denoise_level", "light"))
    suppressor.update_noise(audio)
    variants["спектральный"] = suppressor.process(trimmed)
    gtcrn = denoise_gtcrn(audio, RATE)
    if gtcrn is not None:
        variants["GTCRN"] = trim_speech(gtcrn, RATE)

    transcriber = Transcriber(cfg)
    for label, data in variants.items():
        print(f"{label}: {transcriber.transcribe(data)!r}")


if __name__ == "__main__":
    main()
