"""Ручная проверка PCM с телефона и ответа сервера."""

from manual_probe import run


if __name__ == "__main__":
    run([{"type": "end"}], audio=True)
