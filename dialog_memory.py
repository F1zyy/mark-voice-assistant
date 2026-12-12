"""Короткая память диалога Марка (только в RAM)."""

from __future__ import annotations

from collections import deque

_history: deque[dict[str, str]] = deque(maxlen=8)
_last_question = ""


def remember(role: str, text: str) -> None:
    if text:
        _history.append({"role": role, "content": text})


def messages() -> list[dict[str, str]]:
    return [dict(item) for item in _history]


def set_question(text: str) -> None:
    global _last_question
    _last_question = text


def last_question() -> str:
    return _last_question


def clear() -> None:
    _history.clear()
    _last_question = ""


def is_confirmation(text: str) -> bool:
    low = text.lower().strip()
    return any(
        word in low
        for word in ("да", "ага", "конечно", "верно", "открой", "выбери", "первый", "второй", "третий")
    )
