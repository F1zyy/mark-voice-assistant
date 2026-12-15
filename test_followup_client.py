"""Проверка продолжения диалога: вопрос → «да»."""

from manual_probe import run, text_messages


if __name__ == "__main__":
    run(text_messages(
        "сделай что-нибудь с музыкой",
        "да, включи",
    ))
