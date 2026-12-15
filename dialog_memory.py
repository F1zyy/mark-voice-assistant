"""Короткая память диалога Марка в RAM, раздельно для каждого соединения."""

from __future__ import annotations

import re
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class _Session:
    history: deque[dict[str, str]] = field(default_factory=lambda: deque(maxlen=8))
    question: str = ""
    deadline: float = 0


_current: ContextVar[_Session | None] = ContextVar("mark_dialog", default=None)


def start_session() -> None:
    """Вызывать в задаче сокета до asyncio.to_thread: копируется ссылка на сессию."""
    _current.set(_Session())


def _session() -> _Session:
    state = _current.get()
    if state is None:
        state = _Session()
        _current.set(state)
    return state


def remember(role: str, text: str) -> None:
    if text:
        _session().history.append({"role": role, "content": text})


def messages() -> list[dict[str, str]]:
    return [dict(item) for item in _session().history]


def set_question(text: str) -> None:
    state = _session()
    state.question = text
    state.deadline = time.monotonic() + 10.0 if text else 0


def last_question() -> str:
    state = _session()
    if state.question and time.monotonic() >= state.deadline:
        state.question = ""
    return state.question


def clear() -> None:
    state = _session()
    state.history.clear()
    set_question("")


def is_confirmation(text: str) -> bool:
    """Только явное согласие, не «да» внутри «когда» и не «да, не надо»."""
    return bool(re.fullmatch(r"(?:да|ага|конечно|верно|подтверждаю)[.!]?", text.casefold().strip()))
