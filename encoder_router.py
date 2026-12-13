"""Второй слой роутера:small русский энкодер, если правила не сработали."""

from __future__ import annotations

import copy
import re

import numpy as np

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
THRESHOLD = 0.72
MARGIN = 0.08

TEMPLATES: list[tuple[str, dict]] = []
for phrase, action in (
    ("включи музыку", "play"),
    ("запусти музыку", "play"),
    ("включи трек", "play"),
    ("продолжи песню", "play"),
    ("играй музыку", "play"),
    ("выключи музыку", "stop"),
    ("останови музыку", "stop"),
    ("стоп музыка", "stop"),
    ("пауза музыки", "pause"),
    ("поставь музыку на паузу", "pause"),
    ("следующая песня", "next"),
    ("следующий трек", "next"),
    ("переключи песню", "next"),
    ("предыдущая песня", "previous"),
    ("предыдущий трек", "previous"),
):
    TEMPLATES.append((phrase, {"tool": "phone_music", "arguments": {"action": action}}))

for phrase in ("открой настройки", "настройки телефона", "открой параметры"):
    TEMPLATES.append((phrase, {"tool": "phone_open_settings", "arguments": {"section": ""}}))
for phrase in ("открой приложение", "запусти приложение", "открой программу"):
    TEMPLATES.append((phrase, {"tool": "phone_open_app", "arguments": {"app": ""}}))
for phrase in ("сделай громче", "увеличь громкость", "погромче"):
    TEMPLATES.append((phrase, {"tool": "phone_volume", "arguments": {"direction": "up"}}))
for phrase in ("сделай тише", "уменьши громкость", "потише"):
    TEMPLATES.append((phrase, {"tool": "phone_volume", "arguments": {"direction": "down"}}))
for phrase in ("выключи звук", "заглуши телефон", "без звука"):
    TEMPLATES.append((phrase, {"tool": "phone_volume", "arguments": {"direction": "mute"}}))
for phrase in ("поставь будильник", "разбуди меня", "будильник на утро"):
    TEMPLATES.append((phrase, {"tool": "phone_alarm", "arguments": {"hour": 7, "minute": 0, "label": "Марк"}}))
for phrase in ("включи фонарик", "посвети", "фонарик"):
    TEMPLATES.append((phrase, {"tool": "phone_torch", "arguments": {"on": True}}))
for phrase in ("выключи фонарик", "погаси свет"):
    TEMPLATES.append((phrase, {"tool": "phone_torch", "arguments": {"on": False}}))
for phrase in ("покажи уведомление", "напиши уведомление", "уведомление"):
    TEMPLATES.append((phrase, {"tool": "phone_notify", "arguments": {"text": ""}}))
for phrase in ("пауза", "продолжи", "поставь на паузу"):
    TEMPLATES.append((phrase, {"tool": "phone_media", "arguments": {"action": "play_pause"}}))

for phrase, when in (
    ("что сегодня", "today"),
    ("планы на сегодня", "today"),
    ("календарь на сегодня", "today"),
    ("что завтра", "tomorrow"),
    ("планы на завтра", "tomorrow"),
    ("ближайшее событие", "next"),
    ("что дальше по плану", "next"),
):
    TEMPLATES.append((phrase, {"tool": "phone_calendar", "arguments": {"when": when}}))

_embedder = None
_prototypes: list[tuple[np.ndarray, dict]] = []
LAST_BEST = 0.0
LAST_SECOND = 0.0


def _get_embedder():
    global _embedder
    if _embedder is None:
        from fastembed import TextEmbedding

        _embedder = TextEmbedding(model_name=MODEL)
    return _embedder


def build() -> None:
    global _prototypes
    vectors = list(_get_embedder().embed([phrase for phrase, _ in TEMPLATES]))
    _prototypes = [
        (np.asarray(vector, dtype="float32"), copy.deepcopy(action))
        for vector, (_, action) in zip(vectors, TEMPLATES)
    ]


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))


def _clean(text: str) -> str:
    text = text.strip().lower().replace(".", " ").replace("-", " ")
    text = re.sub(r"^(откройте|открой|запусти|покажи)\s+", "", text)
    return text.strip(" .,!?")


def route(text: str) -> tuple[dict | None, str | None, float]:
    """Возвращает (action, метка, score) или (None, None, score)."""
    global LAST_BEST, LAST_SECOND
    LAST_BEST = 0.0
    LAST_SECOND = 0.0
    if not _prototypes:
        build()
    vector = np.asarray(list(_get_embedder().embed([text]))[0], dtype="float32")
    scores = [( _cosine(vector, prototype), action) for prototype, action in _prototypes]
    scores.sort(key=lambda pair: pair[0], reverse=True)
    if not scores:
        return None, None, 0.0
    best_score, best_action = scores[0]
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    LAST_BEST = best_score
    LAST_SECOND = second_score
    if best_score < THRESHOLD or best_score - second_score < MARGIN:
        return None, None, best_score

    action = copy.deepcopy(best_action)
    tool = action["tool"]
    args = action["arguments"]
    low = text.lower()

    if tool == "phone_open_app":
        args["app"] = _clean(low)
        if not args["app"]:
            return None, None, best_score
    elif tool == "phone_navigate":
        match = re.search(r"\bдо\s+(.+)$", low) or re.search(r"маршрут\s+(.+)$", low)
        if not match:
            return None, None, best_score
        args["destination"] = match.group(1).strip(" .,!?")
        args["mode"] = "walking" if "пешком" in low else "transit" if "транспорт" in low else "driving"
    elif tool == "phone_alarm":
        match = re.search(r"(\d{1,2})[:\s]+(\d{2})", low)
        if match:
            args["hour"], args["minute"] = int(match.group(1)), int(match.group(2))
    elif tool == "phone_notify":
        args["text"] = text

    return action, "EMB", best_score
