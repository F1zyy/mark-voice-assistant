"""Ручная проверка текстового запроса и сохранения голосового ответа."""

from tools.diagnostics.probe import run, text_messages


if __name__ == "__main__":
    run(text_messages("Марк, открой блокнот"), save_audio=True)
