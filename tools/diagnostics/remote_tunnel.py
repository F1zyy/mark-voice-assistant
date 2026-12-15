"""Ручная проверка тестового сервера по WSS, без локальных данных телефона."""

from tools.diagnostics.probe import run, text_messages


if __name__ == "__main__":
    run(text_messages("открой галерею"), remote=True)
