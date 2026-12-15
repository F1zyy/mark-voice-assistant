"""Ручная проверка распознавания слова-триггера в WAV."""


def main() -> None:
    from pathlib import Path

    from jarvis_core import Config
    from voice_input import BLOCK, WakeStream, read_audio, wake_pattern

    cfg = Config.load()
    wake = WakeStream(cfg)
    trigger = wake_pattern(cfg["wake_word"])
    data = read_audio(Path(__file__).resolve().parent / "models" / "test_voice.wav")
    detected = False
    for offset in range(0, len(data), BLOCK):
        text = wake.feed(data[offset : offset + BLOCK])
        if text:
            print(repr(text))
            detected |= bool(trigger.search(text))
    if not detected:
        raise SystemExit("Слово-триггер не найдено.")
    print("Слово-триггер найдено.")


if __name__ == "__main__":
    main()
