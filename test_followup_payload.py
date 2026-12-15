"""Проверка: ответ без слова «Марк» с флагом followup."""

from manual_probe import run


if __name__ == "__main__":
    run([
        {"type": "text", "text": "сделай что-нибудь с музыкой"},
        {"type": "text", "text": "да", "followup": True},
    ])
