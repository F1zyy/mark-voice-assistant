"""Имитация телефона: конец фразы с текстом от телефонного ASR."""

from tools.diagnostics.probe import run


if __name__ == "__main__":
    run([{"type": "end", "asr_text": phrase} for phrase in (
        "что сегодня",
        "что завтра",
        "ближайшее событие",
    )])
