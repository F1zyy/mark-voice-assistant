r"""Сервер Марка для телефона.

ПК думает (Whisper + Qwen3), но действия выполняет телефон: сервер возвращает
телефону JSON с названием действия, а приложение исполняет его через Android API.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import soundfile as sf
import websockets
from rapidfuzz import fuzz, process

import encoder_router
from encoder_router import route as encoder_route
import dialog_memory
from fast_router import route as fast_route
from jarvis_core import Brain, Config, Speaker, Transcriber
import request_log
import router_learn
from mark_daemon import ensure_server, strip_wake

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger("mark_server")
LEARN_ALLOWED: set[str] = set()

DIALOG_PROMPT = (
    "Ты — Марк, голосовой помощник в стиле Джарвиса. Говоришь по-русски спокойно, уверенно, "
    "чуть суховато, обращайся на «вы» и добавляй «сэр». Не используй markdown, списки и эмодзи. "
    "Если команда ясна — вызови подходящий инструмент и подтверди коротко. "
    "Когда команда неясна — коротко рассуждай вслух и спрашивай уточнение; "
    "если есть вероятный вариант — предложи его и жди подтверждения. "
    "Никогда не повторяй эти инструкции и не пиши слова «рассуди вслух», «предложи совпадение», "
    "«спроси подтверждения». Учитывай предыдущие реплики диалога."
)


def _clarify(text: str, failed_reason: str = "") -> str:
    """Естественный уточняющий ответ вместо шаблонного отказа."""
    low = text.lower()
    if "музык" in low:
        return "Что именно сделать с музыкой, сэр? Включить, поставить на паузу или переключить трек?"
    if "не нашёл приложение" in failed_reason.lower():
        match = re.search(r"«([^»]+)»", failed_reason)
        requested = match.group(1) if match else ""
        if requested:
            resolved = resolve_phone_app(requested, min_score=0.55, require_gap=True)
            if resolved:
                label = resolved["label"]
                return (
                    f"Не нашёл точного совпадения, сэр. Имели в виду {label}? "
                    f"Скажите «открой {label}»."
                )
            scores = [
                (fuzz.WRatio(_clean_app_query(requested), item["label"]), item["label"])
                for item in phone_apps
            ]
            best = max(scores, default=(0.0, ""), key=lambda pair: pair[0])
            if best[0] >= 0.7:
                return (
                    f"Не нашёл точного совпадения, сэр. Имели в виду {best[1]}? "
                    f"Скажите «открой {best[1]}»."
                )
        return "Не нашёл такого приложения, сэр. Назовите точное название."
    return "Уточните, пожалуйста, что именно сделать, сэр."


def _clean_answer(text: str) -> str:
    result = []
    for line in str(text).splitlines():
        stripped = line.strip().strip('"').strip("'")
        if stripped.lower().startswith(
            ("рассуди вслух", "предложи совпадение", "спроси подтверждения", "пользователь ")
        ):
            continue
        result.append(line.strip())
    answer = " ".join(part for part in result if part).strip()
    if not answer:
        return answer
    parts = re.split(r"(?<=[.!?])\s+", answer)
    return " ".join(part[:1].upper() + part[1:] if part else part for part in parts)


def setup_logging() -> None:
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(ROOT / "mark_server.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)


def say(message: str) -> None:
    logger.info(message)


cfg: Config
brain: Brain
speaker: Speaker
transcriber: Transcriber
phone_apps: list[dict] = []


def phone_tools() -> list[dict]:
    names = ", ".join(item["label"] for item in phone_apps[:100]) or "список ещё не получен"
    return [
        {
            "type": "function",
            "function": {
                "name": "phone_open_settings",
                "description": "Открыть Настройки на телефоне. Разделы: wifi, sound, display, battery. Пустое значение — главный экран.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "section": {
                            "type": "string",
                            "enum": ["", "wifi", "sound", "display", "battery"],
                            "description": "Раздел настроек",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_open_app",
                "description": f"Открыть приложение на телефоне. Установленные приложения: {names}.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app": {"type": "string", "description": "Название приложения на телефоне"}
                    },
                    "required": ["app"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_media",
                "description": "Управление музыкой/видео на телефоне: пауза, продолжить, следующая, предыдущая.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["play_pause", "next", "previous"],
                        }
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_volume",
                "description": "Изменить громкость медиа на телефоне.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "direction": {
                            "type": "string",
                            "enum": ["up", "down", "mute", "unmute"],
                        }
                    },
                    "required": ["direction"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_alarm",
                "description": "Поставить будильник на телефоне (откроется приложение Часы с готовым временем).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "hour": {"type": "integer", "description": "Час от 0 до 23"},
                        "minute": {"type": "integer", "description": "Минуты от 0 до 59"},
                        "label": {"type": "string", "description": "Название будильника"},
                    },
                    "required": ["hour", "minute"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_torch",
                "description": "Включить или выключить фонарик телефона.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "on": {"type": "boolean", "description": "true — включить, false — выключить"}
                    },
                    "required": ["on"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_notify",
                "description": "Показать уведомление на телефоне с текстом.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Текст уведомления"}
                    },
                    "required": ["text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_music",
                "description": "Управление музыкой на телефоне. play — открыть музыкальное приложение и начать воспроизведение, pause/stop — выключить, next/previous — переключить трек.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["play", "pause", "stop", "next", "previous"],
                        },
                        "app": {
                            "type": "string",
                            "description": "Музыкальное приложение, по умолчанию Яндекс Музыка",
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_calendar",
                "description": "Показать события локального календаря: сегодня, завтра или ближайшее.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "when": {
                            "type": "string",
                            "enum": ["today", "tomorrow", "next"],
                            "description": "today — сегодня, tomorrow — завтра, next — ближайшее событие",
                        }
                    },
                    "required": ["when"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "phone_navigate",
                "description": "Построить маршрут в Google Maps до адреса или места от текущего местоположения.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "destination": {
                            "type": "string",
                            "description": "Адрес или название места, например: Пушкина, 10",
                        },
                        "mode": {
                            "type": "string",
                            "enum": ["driving", "walking", "transit"],
                            "description": "driving — на машине, walking — пешком, transit — на транспорте",
                        },
                    },
                    "required": ["destination"],
                },
            },
        },
    ]


PHONE_TOOL_NAMES = {
    "phone_open_settings",
    "phone_open_app",
    "phone_media",
    "phone_volume",
    "phone_alarm",
    "phone_torch",
    "phone_notify",
    "phone_navigate",
    "phone_music",
    "phone_calendar",
}

APP_ALIASES = {
    "ютуб": "YouTube",
    "ютюб": "YouTube",
    "youtube": "YouTube",
    "гугл": "Google",
    "google": "Google",
    "браузер": "Mi Браузер",
    "mi браузер": "Mi Браузер",
    "настройки": "Настройки",
    "телеграм": "Telegram",
    "телега": "Telegram",
    "инстаграм": "Instagram",
    "инста": "Instagram",
    "ватсап": "WhatsApp",
    "музыка": "Яндекс Музыка",
    "яндекс музыка": "Яндекс Музыка",
    "яндекс музыку": "Яндекс Музыка",
    "яндекс.музыку": "Яндекс Музыка",
    "яндекс мужику": "Яндекс Музыка",
    "яндекс старт": "Яндекс Старт",
    "яндекс карты": "Карты",
    "яндекс еда": "Яндекс Еда",
    "бравл старс": "Brawl Stars",
    "бравлстарс": "Brawl Stars",
    "броволстарс": "Brawl Stars",
    "bravo stars": "Brawl Stars",
    "бравл": "Brawl Stars",
    "галерия": "Галерея",
    "галерею": "Галерея",
    "браул": "Brawl Stars",
    "браул старс": "Brawl Stars",
    "брол старс": "Brawl Stars",
    "бролстарс": "Brawl Stars",
    "бролстос": "Brawl Stars",
    "бравлстас": "Brawl Stars",
    "brawl stars": "Brawl Stars",
    "к току": "YouTube",
    "тикток": "TikTok",
    "тик-ток": "TikTok",
    "тик ток": "TikTok",
    "tiktok": "TikTok",
    "тиктокер": "TikTok",
}


def _clean_app_query(name: str) -> str:
    text = (name or "").strip().lower().replace(".", " ").replace(",", " ").replace("-", " ")
    text = re.sub(
        r"^(откройте|открой|откроет|открыть|открути|запустите|запусти|запустить)\s+",
        "",
        text,
    )
    text = re.sub(r"^(ойте|ой|те|и|а)\s+", "", text)
    text = re.sub(r"[?!,.:;].*$", "", text)
    text = re.sub(r"\b(чё|что|знаем|вы|мне|надо|пожалуйста|кажется)\b.*$", "", text)
    return text.strip(" .,!?-")


def _stem_ru(word: str) -> str:
    """Привести русское слово к корню: галерея/галерия/галерею -> галер."""
    if not re.search(r"[а-яё]", word) or len(word) <= 4:
        return word
    for ending in (
        "иями", "ями", "ами", "ией", "иях", "ах", "ях", "ею", "ея", "ию", "ия",
        "ов", "ев", "ий", "ый", "ая", "ое", "ые", "ья", "ью", "ей", "ой", "ем",
        "ом", "им", "ым", "их", "ых", "ою", "у", "ю", "а", "я", "е", "и", "ь",
    ):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _word_tokens(text: str) -> set[str]:
    return {_stem_ru(word) for word in re.findall(r"[a-zа-яё0-9]+", text.lower())}


def app_match_score(query: str, label: str) -> float:
    """Считает совпадение по Significant-словам, а не по общему префиксу."""
    q_tokens, l_tokens = _word_tokens(query), _word_tokens(label)
    if not q_tokens or not l_tokens:
        return 0.0
    score = len(q_tokens & l_tokens) / max(len(q_tokens), len(l_tokens))
    norm_q = re.sub(r"\s+", "", query.lower())
    norm_l = re.sub(r"\s+", "", label.lower())
    if norm_q == norm_l:
        return 1.0
    if norm_q and (norm_q in norm_l or norm_l in norm_q):
        score = max(score, 0.85)
    if score < 0.7:
        # Нечёткий поиск не должен перебивать явное различие второй части названия.
        score = max(score, fuzz.token_set_ratio(query, label) / 100 * 0.75)
    return score


def _app_scores(name: str) -> list[tuple[float, dict]]:
    if not phone_apps or not name:
        return []
    query = _clean_app_query(name)
    if query in APP_ALIASES:
        query = APP_ALIASES[query]
    scored = [(app_match_score(query, item["label"]), item) for item in phone_apps]
    return sorted(scored, key=lambda pair: pair[0], reverse=True)


def resolve_phone_app(name: str, min_score: float = 0.7, require_gap: bool = False) -> dict | None:
    scores = _app_scores(name)
    if not scores:
        return None
    best_score, best_item = scores[0]
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    if best_score < min_score:
        return None
    if require_gap and best_score - second_score < 0.15:
        return None
    return best_item


def _phone_allowed(name: str, text: str) -> bool:
    if dialog_memory.last_question() and dialog_memory.is_confirmation(text):
        return True
    low = text.lower()
    if name == "phone_open_settings":
        return any(word in low for word in ("настройк", "параметр", "settings"))
    if name == "phone_open_app":
        return any(word in low for word in ("откр", "запуст"))
    if name == "phone_media":
        return any(word in low for word in ("пауз", "продолж", "следующ", "предыдущ", "песн", "трек", "play"))
    if name == "phone_volume":
        return any(word in low for word in ("громч", "тиш", "звук", "громкост"))
    if name == "phone_alarm":
        return any(word in low for word in ("будильник", "разбуди", "встать"))
    if name == "phone_torch":
        return any(word in low for word in ("фонарик", "подсветк", "torch"))
    if name == "phone_notify":
        return any(word in low for word in ("уведомлен", "напомни", "сообщение"))
    if name == "phone_navigate":
        return any(
            word in low
            for word in (
                "маршрут", "проложи", "проложить", "доехать", "навигатор",
                "карты до", "дойти", "путь до",
            )
        )
    if name == "phone_music":
        return any(
            word in low
            for word in ("музык", "песн", "трек", "плейлист", "play")
        )
    if name == "phone_calendar":
        return any(
            word in low
            for word in ("сегодня", "завтра", "календар", "планы", "событи", "встреч")
        )
    return False


def _textual_phone_tool(answer: str) -> tuple[str, dict] | None:
    import re

    match = re.match(r"^\s*([a-z_]+)\s*(\{.*\})\s*$", answer, re.S)
    if not match or match.group(1) not in PHONE_TOOL_NAMES:
        return None
    try:
        return match.group(1), json.loads(match.group(2))
    except json.JSONDecodeError:
        return match.group(1), {}


def _execute_phone(name: str, arguments: dict, text: str) -> str:
    if not _phone_allowed(name, text):
        return "Отклонено: действие не подтверждено фразой"
    if name == "phone_open_settings":
        section = str(arguments.get("section", ""))
        return f"Открою настройки телефона после разблокировки, сэр{': ' + section if section else ''}"
    if name == "phone_open_app":
        requested = str(arguments.get("app", ""))
        app = resolve_phone_app(requested, min_score=0.7, require_gap=True)
        if not app:
            scores = _app_scores(requested)
            best_score, best_item = scores[0] if scores else (0.0, None)
            second_score = scores[1][0] if len(scores) > 1 else 0.0
            # Очевидное совпадение (например «галерия» -> «Галерея») открываем сразу.
            if best_item and best_score >= 0.5 and best_score - second_score >= 0.15:
                say(f"Нечёткое совпадение: {requested} -> {best_item['label']} ({best_score:.2f})")
                app = best_item
            else:
                say(f"Не найдено приложение: {requested}")
                if best_item and best_score >= 0.5:
                    return (
                        f"Не нашёл «{requested}». Возможно, вы имели в виду "
                        f"{best_item['label']}? Скажите «открой {best_item['label']}»."
                    )
                return f"Не нашёл приложение «{requested}» на телефоне"
        arguments["package"] = app["package"]
        arguments["app"] = app["label"]
        return f"Открою {app['label']} после разблокировки, сэр"
    if name == "phone_media":
        action = str(arguments.get("action", "play_pause"))
        return {
            "play_pause": "Пауза/продолжение на телефоне",
            "next": "Следующая песня на телефоне",
            "previous": "Предыдущая песня на телефоне",
        }.get(action, "Неизвестное медиа-действие")
    if name == "phone_volume":
        direction = str(arguments.get("direction", "up"))
        return {
            "up": "Громкость телефона увеличена",
            "down": "Громкость телефона уменьшена",
            "mute": "Звук телефона выключен",
            "unmute": "Звук телефона включён",
        }.get(direction, "Неизвестное направление громкости")
    if name == "phone_alarm":
        try:
            hour = int(arguments.get("hour", 7))
            minute = int(arguments.get("minute", 0))
        except (TypeError, ValueError):
            return "Не понял время будильника"
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return "Некорректное время будильника"
        label = str(arguments.get("label", "Марк"))
        arguments["hour"], arguments["minute"], arguments["label"] = hour, minute, label
        return f"Будильник на {hour:02d}:{minute:02d} подготовлю после разблокировки, сэр"
    if name == "phone_torch":
        return "Включаю фонарик, сэр" if arguments.get("on", True) else "Выключаю фонарик, сэр"
    if name == "phone_notify":
        text = str(arguments.get("text", ""))
        return f"Показываю уведомление: {text}" if text else "Пустое уведомление"
    if name == "phone_calendar":
        import calendar_events

        when = str(arguments.get("when", "today"))
        if when == "tomorrow":
            return calendar_events.list_for(1)
        if when == "next":
            return calendar_events.next_event()
        return calendar_events.list_for(0)
    if name == "phone_music":
        action = str(arguments.get("action", "play"))
        if action not in ("play", "pause", "stop", "next", "previous"):
            action = "play"
        app = str(arguments.get("app", "") or "Яндекс Музыка")
        resolved = resolve_phone_app(app) or {
            "label": "Яндекс Музыка",
            "package": "ru.yandex.music",
        }
        arguments["action"] = action
        arguments["app"] = resolved["label"]
        arguments["package"] = resolved["package"]
        messages = {
            "play": f"Включаю {resolved['label']}, сэр",
            "pause": f"Выключаю музыку в {resolved['label']}, сэр",
            "stop": f"Останавливаю музыку в {resolved['label']}, сэр",
            "next": "Следующая песня, сэр",
            "previous": "Предыдущая песня, сэр",
        }
        return messages[action]
    if name == "phone_navigate":
        destination = str(arguments.get("destination", "")).strip()
        if not destination:
            return "Уточните адрес, сэр"
        mode = str(arguments.get("mode", "driving"))
        if mode not in ("driving", "walking", "transit"):
            mode = "driving"
        arguments["destination"] = destination
        arguments["mode"] = mode
        return f"Открою маршрут до {destination} после разблокировки, сэр"
    return "Неизвестное действие"


def handle_text(
    text: str, asr_source: str = "TEXT", followup: bool = False
) -> tuple[str, str, bytes | None, dict | None]:
    text = strip_wake(text, cfg)
    if asr_source == "ASR-PHONE":
        # Wake-word распознаватель иногда оставляет хвост «к» («Марк» -> «к»).
        text = re.sub(r"^\s*к\b[\s,:\-]*", "", text, flags=re.I).strip()
    if not text:
        return "", "Не расслышал вас, сэр. Повторите, пожалуйста.", None, None
    say(f"Вы: {text}")
    dialog_memory.remember("user", text)
    started = time.monotonic()

    actions: list[dict] = []
    answer = ""
    route_label = "TEXT"
    failed_reason = ""
    fast_action, fast_answer = (None, None) if followup else fast_route(text)
    if fast_action:
        result = _execute_phone(fast_action["tool"], fast_action["arguments"], text)
        if any(word in result.lower() for word in ("не нашёл", "уточните", "отклонено", "не понял")):
            failed_reason = result
            say(f"FAST miss: {result}")
        else:
            actions = [
                {
                    "name": fast_action["tool"],
                    "args": fast_action["arguments"],
                    "result": result,
                }
            ]
            answer = fast_answer or result
            route_label = "FAST"
            say(f"FAST: {fast_action['tool']} ({time.monotonic() - started:.2f} с)")
    if not actions and not followup:
        # Голое название приложения без глагола.
        bare = resolve_phone_app(text, min_score=0.8, require_gap=True)
        if bare:
            result = _execute_phone(
                "phone_open_app", {"app": bare["label"]}, f"открой {text}"
            )
            if result and "не нашёл" not in result.lower():
                actions = [
                    {
                        "name": "phone_open_app",
                        "args": {"app": bare["label"], "package": bare["package"]},
                        "result": result,
                    }
                ]
                answer = f"Открою {bare['label']} после разблокировки, сэр"
                route_label = "FAST"
                say(f"FAST bare: {bare['label']}")
    if not actions and not followup:
        learned_action, learned_answer = router_learn.route(text)
        if learned_action and _phone_allowed(learned_action["tool"], text):
            result = _execute_phone(learned_action["tool"], learned_action["arguments"], text)
            if any(
                word in result.lower()
                for word in ("не нашёл", "уточните", "отклонено", "не понял")
            ):
                say(f"LEARNED miss: {result}")
                router_learn.forget(text)
                failed_reason = result
            else:
                actions = [
                    {
                        "name": learned_action["tool"],
                        "args": learned_action["arguments"],
                        "result": result,
                    }
                ]
                answer = learned_answer or result
                if "сэр" not in answer.lower():
                    answer = f"{answer.rstrip(' .')}, сэр"
                route_label = "LEARNED"
                say(f"LEARNED: {learned_action['tool']} ({time.monotonic() - started:.2f} с)")
    emb_best = 0.0
    emb_second = 0.0
    if not actions and not followup:
        emb_action, emb_label, emb_score = encoder_route(text)
        emb_best = emb_score
        emb_second = encoder_router.LAST_SECOND
        if re.search(
            r"\b(откройте|открой|открыть|запустите|запусти|запустить)\b", text.lower()
        ):
            if emb_action and emb_action["tool"] not in (
                "phone_open_app",
                "phone_open_settings",
            ):
                say(f"EMB пропущен: глагол открытия, но инструмент {emb_action['tool']}")
                emb_action = None
        if emb_action and _phone_allowed(emb_action["tool"], text):
            result = _execute_phone(emb_action["tool"], emb_action["arguments"], text)
            if result and not any(
                word in result.lower() for word in ("не нашёл", "уточните", "отклонено", "не понял")
            ):
                actions = [
                    {
                        "name": emb_action["tool"],
                        "args": emb_action["arguments"],
                        "result": result,
                    }
                ]
                answer = result if "сэр" in result.lower() else f"Готово. {result}"
                route_label = "EMB"
                say(f"EMB: {emb_action['tool']} ({emb_score:.2f}, {time.monotonic() - started:.2f} с)")
    if not actions and failed_reason:
        answer = _clarify(text, failed_reason)
        route_label = "CLARIFY"
        say(f"CLARIFY: {answer}")
    if not actions and not failed_reason:
        brain.history = [{"role": "system", "content": DIALOG_PROMPT}] + dialog_memory.messages()
        if failed_reason:
            brain.history.append(
                {
                    "role": "system",
                    "content": (
                        "Предыдущая попытка выполнить команду не удалась: " + failed_reason +
                        ". Если причина — неясное название, не вызывай инструмент, "
                        "а задай уточняющий вопрос, предложив вероятный вариант."
                    ),
                }
            )
        answer, actions = brain.ask_with_tools(
            text,
            phone_tools(),
            lambda name, arguments: _execute_phone(name, arguments, text),
        )
        route_label = "FOLLOWUP" if followup else "QWEN"
        say(f"{route_label}: ({time.monotonic() - started:.2f} с)")
        if route_label == "QWEN" and actions:
            last = actions[-1]
            router_learn.learn_async(
                brain,
                text,
                {"tool": last["name"], "arguments": last["args"]},
                {
                    "best": emb_best,
                    "second": emb_second,
                    "threshold": encoder_router.THRESHOLD,
                    "failed_reason": failed_reason,
                },
                LEARN_ALLOWED,
                say,
            )
    if not actions and route_label != "CLARIFY":
        textual = _textual_phone_tool(answer)
        if textual:
            name, arguments = textual
            result = _execute_phone(name, arguments, text)
            actions = [{"name": name, "args": arguments, "result": result}]
            answer = f"Готово. {result}"
    if not actions and route_label != "CLARIFY":
        low = text.lower()

        def fallback(name: str, arguments: dict) -> None:
            nonlocal answer
            result = _execute_phone(name, arguments, text)
            actions.append({"name": name, "args": arguments, "result": result})
            answer = f"Готово. {result}"

        if any(word in low for word in ("включи музыку", "запусти музыку", "включи музон")):
            fallback("phone_music", {"action": "play"})
        elif any(word in low for word in ("выключи музыку", "останови музыку")):
            fallback("phone_music", {"action": "stop"})
        elif "музык" in low and any(word in low for word in ("следующ", "переключи")):
            fallback("phone_music", {"action": "next"})
        elif "музык" in low and any(word in low for word in ("пауз", "продолж")):
            fallback("phone_music", {"action": "pause"})
        elif "пауз" in low or "продолж" in low:
            fallback("phone_media", {"action": "play_pause"})
        elif "следующ" in low:
            fallback("phone_media", {"action": "next"})
        elif "предыдущ" in low:
            fallback("phone_media", {"action": "previous"})
        elif "выключи звук" in low:
            fallback("phone_volume", {"direction": "mute"})
        elif "включи звук" in low:
            fallback("phone_volume", {"direction": "unmute"})
        elif any(word in low for word in ("громч", "погромче")):
            fallback("phone_volume", {"direction": "up"})
        elif any(word in low for word in ("тиш", "потише")):
            fallback("phone_volume", {"direction": "down"})
        elif "фонарик" in low or "подсветк" in low:
            fallback("phone_torch", {"on": "выключ" not in low})
        elif "будильник" in low:
            match = re.search(r"(\d{1,2})[:\s]+(\d{2})", low)
            fallback(
                "phone_alarm",
                {
                    "hour": int(match.group(1)) if match else 7,
                    "minute": int(match.group(2)) if match else 0,
                    "label": "Марк",
                },
            )
        elif "уведомлен" in low:
            fallback("phone_notify", {"text": text})
        elif any(word in low for word in ("маршрут", "проложи", "доехать", "дойти")):
            match = re.search(r"\bдо\s+(.+)$", low)
            destination = match.group(1).strip() if match else text
            mode = "walking" if "пешком" in low else ("transit" if "транспорт" in low else "driving")
            fallback("phone_navigate", {"destination": destination, "mode": mode})
        elif "настройк" in low and any(word in low for word in ("откр", "запуст")):
            arguments = {"section": ""}
            result = _execute_phone("phone_open_settings", arguments, text)
            actions = [{"name": "phone_open_settings", "args": arguments, "result": result}]
            answer = f"Готово. {result}"
        elif any(word in low for word in ("откр", "запуст")):
            match = re.search(r"(?:откройте|открой|запусти|открыть)\s+(.+)", low)
            requested = match.group(1) if match else low
            arguments = {"app": _clean_app_query(requested)}
            result = _execute_phone("phone_open_app", arguments, text)
            actions = [{"name": "phone_open_app", "args": arguments, "result": result}]
            answer = f"Готово. {result}"

    phone_action = None
    if actions:
        last = actions[-1]
        result = str(last.get("result", ""))
        if "не нашёл" in result.lower() or "отклонено" in result.lower():
            answer = result
        else:
            phone_action = {"tool": last["name"], "arguments": last["args"]}
            if answer.strip().lower() in ("готово.", "готово", "ок", "ok", ""):
                answer = f"{result}, сэр."

    elapsed = time.monotonic() - started
    answer = _clean_answer(answer)
    if not answer:
        answer = _clarify(text, failed_reason)
        route_label = "CLARIFY"
        actions = []
    is_question = "?" in answer or any(
        word in answer.lower()
        for word in ("уточните", "что именно", "возможно, вы", "какое", "подтвердите")
    )
    if not actions and is_question:
        route_label = "CLARIFY"
        dialog_memory.set_question(answer)
    elif actions:
        dialog_memory.set_question("")
    say(f"Марк: {answer} ({elapsed:.2f} с)")
    dialog_memory.remember("assistant", answer)
    tool_name = actions[-1]["name"] if actions else "-"
    request_log.log_request(
        "phone", asr_source, text, route_label, tool_name, answer, elapsed
    )
    return text, answer, speaker.synthesize_bytes(answer), phone_action


def handle_audio(
    raw: bytes, asr_text: str = ""
) -> tuple[str, str, bytes | None, dict | None]:
    if asr_text and len(asr_text) >= 3 and re.search(r"[a-zа-яё]", asr_text, re.I):
        say(f"ASR-PHONE: {asr_text}")
        return handle_text(asr_text, "ASR-PHONE")

    audio = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    if audio.size < 1600:
        return "", "Не расслышал команду. Повторите, пожалуйста.", None, None
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = tmp.name
    try:
        sf.write(path, audio, 16000)
        text = transcriber.transcribe(path)
        say(f"WHISPER: {text}")
    finally:
        Path(path).unlink(missing_ok=True)
    return handle_text(text, "WHISPER")


async def handler(websocket) -> None:
    query = parse_qs(urlparse(websocket.request.path).query)
    token = query.get("token", [""])[0]
    if token != cfg["server_token"]:
        await websocket.close(1008, "bad token")
        return
    say(f"Подключился клиент {websocket.remote_address}")
    audio = bytearray()
    try:
        async for message in websocket:
            if isinstance(message, bytes):
                audio.extend(message)
                continue
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            kind = data.get("type")
            if kind == "hello":
                global phone_apps
                phone_apps = [
                    {"label": str(item.get("label", "")), "package": str(item.get("package", ""))}
                    for item in (data.get("apps") or [])
                    if item.get("label") and item.get("package")
                ]
                say(f"Получен список приложений телефона: {len(phone_apps)}")
                (ROOT / "phone_apps.txt").write_text(
                    "\n".join(f'{item["label"]} | {item["package"]}' for item in phone_apps),
                    encoding="utf-8",
                )
                say("Полный список: jarvis\\phone_apps.txt")
                say("Приложения: " + ", ".join(item["label"] for item in phone_apps[:40]))
                continue
            if kind == "text":
                result = await asyncio.to_thread(
                    handle_text,
                    str(data.get("text", "")),
                    "FOLLOWUP" if data.get("followup") else "TEXT",
                    bool(data.get("followup")),
                )
            elif kind == "end":
                asr_text = str(data.get("asr_text") or "").strip()
                result = await asyncio.to_thread(handle_audio, bytes(audio), asr_text)
                audio.clear()
            else:
                continue
            transcript, answer, wav, phone_action = result
            payload = {
                "type": "answer",
                "transcript": transcript,
                "text": answer,
                "awaiting_reply": bool(
                    phone_action is None
                    and (route_label == "CLARIFY" or bool(dialog_memory.last_question()))
                ),
            }
            if phone_action:
                payload["action"] = phone_action
            await websocket.send(json.dumps(payload, ensure_ascii=False))
            if wav:
                await websocket.send(wav)
            await websocket.send(json.dumps({"type": "done"}, ensure_ascii=False))
    except websockets.ConnectionClosed:
        pass
    finally:
        say("Клиент отключился")


async def serve_forever(host: str, port: int) -> None:
    async with websockets.serve(handler, host, port, max_size=8_000_000):
        await asyncio.Future()


def main() -> None:
    global cfg, brain, speaker, transcriber, LEARN_ALLOWED
    setup_logging()
    cfg = Config.load()
    APP_ALIASES.update(cfg.get("app_aliases", {}))
    say(f"=== Запуск сервера Марка (PID {__import__('os').getpid()}) ===")
    ensure_server(cfg)
    LEARN_ALLOWED = {item["function"]["name"] for item in phone_tools()}
    router_learn.configure(cfg, LEARN_ALLOWED, say)
    brain = Brain(cfg)
    speaker = Speaker(cfg)
    transcriber = Transcriber(cfg)
    host = cfg.get("server_host", "0.0.0.0")
    port = int(cfg.get("server_port", 8765))
    say(f"Сервер слушает ws://{host}:{port}/?token=...")
    asyncio.run(serve_forever(host, port))


if __name__ == "__main__":
    main()
