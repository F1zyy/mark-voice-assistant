"""Проверка диалогового режима: неясные фразы и подтверждения."""

from tools.diagnostics.probe import run, text_messages


if __name__ == "__main__":
    run(text_messages(
        "открой то, не помню как",
        "сделай что-нибудь с музыкой",
        "браул старс",
    ))
