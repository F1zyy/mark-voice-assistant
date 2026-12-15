"""Проверка инструмента phone_music через локальный WebSocket."""

from tools.diagnostics.probe import run, text_messages


if __name__ == "__main__":
    run(text_messages(
        "включи музыку",
        "выключи музыку",
        "следующая песня в яндекс музыке",
        "проложи маршрут до Пушкина 10",
        "открой галерею",
    ))
