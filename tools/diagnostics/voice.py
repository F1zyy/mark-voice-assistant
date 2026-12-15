"""Ручная проверка синтеза речи: создаёт models/test_voice.wav."""


def main() -> None:
    from mark.paths import diagnostic_file

    from mark.core import Config, Speaker

    data = Speaker(Config.load()).synthesize_bytes("Привет, я Марк. Готов к работе.")
    if not data:
        raise SystemExit("Piper не вернул запись. Проверьте конфигурацию и файлы модели.")
    out = diagnostic_file("test_voice.wav", output=True)
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(data)
    print(f"OK: {out}")


if __name__ == "__main__":
    main()
