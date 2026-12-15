"""Имитация телефона: hello со списком приложений -> команда -> action."""

from tools.diagnostics.probe import run, text_messages


if __name__ == "__main__":
    run(text_messages(
        "Тикток",
        "Тик-ток",
        "тик ток",
        "открой тикток",
        "открой YouTube",
    ))
