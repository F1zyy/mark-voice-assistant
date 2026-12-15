"""Отладка распознавания на тестовом WAV."""


def main() -> None:
    from pathlib import Path

    from faster_whisper import WhisperModel

    from mark.paths import ROOT as root, diagnostic_file
    wav = diagnostic_file("test_voice.wav")
    model = WhisperModel("small", device="cpu", compute_type="int8")

    for vad in (False, True):
        print(f"--- vad_filter={vad} ---")
        segments, info = model.transcribe(str(wav), language="ru", vad_filter=vad)
        print("duration:", info.duration, "language:", info.language)
        found = False
        for seg in segments:
            found = True
            print(repr(seg.text), "logprob=", round(seg.avg_logprob, 2), "nospeech=", round(seg.no_speech_prob, 2))
        if not found:
            print("сегментов нет")


if __name__ == "__main__":
    main()
