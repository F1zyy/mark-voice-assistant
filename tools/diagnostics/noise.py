"""Сравнить распознавание шумного WAV до и после шумоподавления."""


def main() -> None:
    from pathlib import Path

    from mark.audio.processing import NoiseSuppressor, StreamingVAD
    from mark.core import Config, Transcriber
    from mark.audio.capture import RATE, read_audio

    from mark.paths import ROOT as root, diagnostic_file
    cfg = Config.load()
    audio = read_audio(diagnostic_file("test_noisy.wav"))

    suppressor = NoiseSuppressor(sample_rate=RATE)
    suppressor.update_noise(audio)
    cleaned = suppressor.process(audio)

    vad = StreamingVAD(float(cfg.get("vad_threshold", 0.5)))
    chunks = [cleaned[i : i + 1600] for i in range(0, len(cleaned), 1600)]
    speech = [vad.is_speech(chunk) for chunk in chunks]
    print(f"VAD: речевых кусков {sum(speech)} из {len(speech)}")

    transcriber = Transcriber(cfg)
    for label, data in (("Шумный", audio), ("Очищенный", cleaned)):
        print(f"{label}: {transcriber.transcribe(data)!r}")


if __name__ == "__main__":
    main()
