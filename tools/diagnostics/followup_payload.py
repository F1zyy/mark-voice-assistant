"""Проверка: ответ без слова «Марк» с флагом followup."""

from tools.diagnostics.probe import run


if __name__ == "__main__":
    run([
        {"type": "text", "text": "сделай что-нибудь с музыкой"},
        {"type": "text", "text": "да", "followup": True},
    ])
