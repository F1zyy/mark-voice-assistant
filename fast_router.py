"""Быстрый роутер: шаблонные команды без вызова Qwen.

Пока покрывает только музыку и навигацию. Всё остальное уходит в основную модель.
"""

from __future__ import annotations

import re

MUSIC_PLAY = ("включи музыку", "запусти музыку", "включи музон", "play music")
MUSIC_STOP = ("выключи музыку", "останови музыку", "стоп музыку")
MUSIC_PAUSE = ("паузу музыку", "пауза музыки", "продолжи музыку", "возобнови музыку")
MUSIC_NEXT = ("следующая песня", "следующий трек", "переключи песню")
MUSIC_PREVIOUS = ("предыдущая песня", "предыдущий трек")

NAV_WORDS = (
    "маршрут", "проложи", "проложить", "доехать", "навигатор", "дойти",
    "карты до", "путь до", "как доехать",
)


def _nav_destination(low: str) -> str:
    match = re.search(r"\bдо\s+(.+)$", low)
    if match:
        return match.group(1).strip(" .,!?")
    match = re.search(r"\bмаршрут\s+(?:до\s+)?(.+)$", low)
    return match.group(1).strip(" .,!?") if match else ""


def route(text: str) -> tuple[dict | None, str | None]:
    """Возвращает (action, быстрый ответ) либо (None, None)."""
    low = (text or "").lower().strip()

    if any(word in low for word in MUSIC_PLAY):
        return (
            {"tool": "phone_music", "arguments": {"action": "play", "app": "Яндекс Музыка"}},
            "Включаю Яндекс Музыку, сэр",
        )
    if any(word in low for word in MUSIC_STOP):
        return (
            {"tool": "phone_music", "arguments": {"action": "stop", "app": "Яндекс Музыка"}},
            "Останавливаю музыку, сэр",
        )
    if any(word in low for word in MUSIC_PAUSE):
        return (
            {"tool": "phone_music", "arguments": {"action": "pause", "app": "Яндекс Музыка"}},
            "Пауза, сэр",
        )
    if any(word in low for word in MUSIC_NEXT):
        return (
            {"tool": "phone_music", "arguments": {"action": "next", "app": "Яндекс Музыка"}},
            "Следующая песня, сэр",
        )
    if any(word in low for word in MUSIC_PREVIOUS):
        return (
            {"tool": "phone_music", "arguments": {"action": "previous", "app": "Яндекс Музыка"}},
            "Предыдущая песня, сэр",
        )

    if any(word in low for word in NAV_WORDS):
        destination = _nav_destination(low)
        if destination:
            mode = "walking" if "пешком" in low else "transit" if "транспорт" in low else "driving"
            return (
                {
                    "tool": "phone_navigate",
                    "arguments": {"destination": destination, "mode": mode},
                },
                f"Открою маршрут до {destination} после разблокировки, сэр",
            )

    # «открой <название>» — почти всегда открытие приложения.
    match = re.match(r"^(?:откройте|открой|запусти|открыть)\s+(.+)$", low)
    if match:
        requested = match.group(1).strip(" .,!?")
        excluded = ("настройк", "параметр", "маршрут", "музык", "песн", "звук")
        if requested and not any(word in requested for word in excluded):
            return (
                {"tool": "phone_open_app", "arguments": {"app": requested}},
                None,
            )

    # Голое название приложения тоже считаем командой открыть.
    clean = low.strip(" .,!?")
    if clean and " " not in clean and re.search(r"[a-zа-яё]", clean):
        return ({"tool": "phone_open_app", "arguments": {"app": clean}}, None)

    return None, None
