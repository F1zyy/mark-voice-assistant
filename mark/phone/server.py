r"""Сервер Марка для телефона.

ПК думает (Whisper + Qwen3), но действия выполняет телефон: сервер возвращает
телефону JSON с названием действия, а приложение исполняет его через Android API.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import hmac
import ipaddress
import threading
from contextvars import ContextVar
from copy import copy
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import websockets
from rapidfuzz import fuzz

from mark import dialog as dialog_memory
from mark.phone.routing import route as fast_route
from mark.core import Brain, Config, Speaker, Transcriber
from mark import telemetry as request_log

from mark.paths import ROOT, local_file
logger = logging.getLogger("mark_server")
MAX_AUDIO_BYTES = 16_000 * 2 * 30
MAX_TEXT_CHARS = 2048
MAX_APPS = 500
_AUDIO_LOCK = threading.Lock()
_PHONE_APPS = ContextVar("phone_apps", default=())
_PHONE_BRAIN = ContextVar("phone_brain", default=None)

DIALOG_PROMPT = (
    "Ты — Марк, голосовой помощник в стиле Джарвиса. Говоришь по-русски спокойно, уверенно, "
    "чуть суховато, обращайся на «вы» и добавляй «сэр». Не используй markdown, списки и эмодзи. "
    "Ты отвечаешь текстом и не управляешь телефоном через ответ. Не говори, что выполнил действие. "
    "Когда команда неясна — задай короткий уточняющий вопрос, не показывая рассуждения; "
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
                for item in _PHONE_APPS.get()
            ]
            best = max(scores, default=(0.0, ""), key=lambda pair: pair[0])
            if best[0] >= 70:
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
    handler = RotatingFileHandler(local_file("mark_server.log", root=ROOT), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)


def say(message: str) -> None:
    logger.info(message)


cfg: Config
brain: Brain
speaker: Speaker
transcriber: Transcriber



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
    if not _PHONE_APPS.get() or not name:
        return []
    query = _clean_app_query(name)
    if query in APP_ALIASES:
        query = APP_ALIASES[query]
    scored = [(app_match_score(query, item["label"]), item) for item in _PHONE_APPS.get()]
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


def _execute_phone(name: str, arguments: dict, text: str) -> str:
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
            if best_item and best_score >= 0.5 and best_score - second_score >= 0.15:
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
            "up": "Увеличиваю громкость телефона",
            "down": "Уменьшаю громкость телефона",
            "mute": "Выключаю звук телефона",
            "unmute": "Включаю звук телефона",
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
        from mark.data import calendar_events as calendar_events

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


def _device_intent(text: str) -> tuple[str, dict] | None:
    raw = re.sub(r"^(?:пожалуйста|марк)[,\s]+", "", text.strip(), flags=re.I)
    plain = raw.rstrip(" .!?")
    low = plain.casefold().replace("ё", "е")
    if re.search(r"\bне\b|[;\n]|\b(?:а затем|а потом)\b", low):
        return None

    exact = {
        "громче": ("phone_volume", {"direction": "up"}),
        "погромче": ("phone_volume", {"direction": "up"}),
        "тише": ("phone_volume", {"direction": "down"}),
        "потише": ("phone_volume", {"direction": "down"}),
        "выключи звук": ("phone_volume", {"direction": "mute"}),
        "включи звук": ("phone_volume", {"direction": "unmute"}),
        "включи фонарик": ("phone_torch", {"on": True}),
        "выключи фонарик": ("phone_torch", {"on": False}),
        "пауза": ("phone_media", {"action": "play_pause"}),
        "продолжи": ("phone_media", {"action": "play_pause"}),
        "продолжи музыку": ("phone_media", {"action": "play_pause"}),
        "возобнови музыку": ("phone_media", {"action": "play_pause"}),
    }
    if low in exact:
        return exact[low]

    if re.fullmatch(r"(?:открой(?:те)?|запусти) (?:настройки|settings)(?: .+)?", low):
        section = next((value for word, value in (
            ("wifi", "wifi"), ("звук", "sound"), ("экран", "display"), ("батар", "battery"),
        ) if word in low), "")
        return "phone_open_settings", {"section": section}

    match = re.fullmatch(r"(?:поставь|установи) будильник (?:на )?(\d{1,2})[: ](\d{2})", low)
    if match:
        hour, minute = map(int, match.groups())
        if hour < 24 and minute < 60:
            return "phone_alarm", {"hour": hour, "minute": minute}

    match = re.fullmatch(r"(?:покажи уведомление|уведомление)\s*[: ]\s*(.{1,256})", plain, re.I)
    if match:
        return "phone_notify", {"text": match.group(1).strip()}

    if re.fullmatch(r"(?:(?:включи|запусти|выключи|останови|стоп|паузу|пауза) (?:музыку|музыки|музон)|"
                    r"(?:следующая|предыдущая) песня|(?:следующий|предыдущий) трек|переключи песню|play music)", low):
        action, _ = fast_route(low)
        if action and action["tool"] == "phone_music":
            return action["tool"], action["arguments"]
    match = re.fullmatch(r"(?:проложи(?: маршрут)?|построй маршрут|маршрут)\s+(?:до\s+)?(.{1,180})", plain, re.I)
    if match:
        destination = match.group(1).strip()
        mode = "walking" if "пешком" in low else "transit" if "транспорт" in low else "driving"
        return "phone_navigate", {"destination": destination, "mode": mode}
    match = re.fullmatch(r"(?:открой(?:те)?|запусти)\s+(.{1,100})", plain, re.I)
    if match and not re.search(r"\b(?:и открой|и включи|или|потом)\b", low):
        return "phone_open_app", {"app": _clean_app_query(match.group(1))}
    if re.fullmatch(r"(?:календарь|встречи|события|планы)(?: на)?(?: сегодня| завтра)?", low):
        return "phone_calendar", {"when": "tomorrow" if "завтра" in low else "today"}
    return None


def _render_audio(answer: str) -> bytes | None:
    if not answer:
        return None
    try:
        with _AUDIO_LOCK:
            return speaker.synthesize_bytes(answer)
    except Exception as exc:
        say(f"TTS: {type(exc).__name__}")
        return None


def handle_text(text: str, asr_source: str = "TEXT", followup: bool = False, *,
                synthesize: bool = True) -> tuple[str, str, bytes | None, dict | None]:
    wake = re.escape(cfg.get("wake_word", "Марк"))
    text = re.sub(r"^\s*" + wake + r"\b[\s,:\-]*", "", text[:MAX_TEXT_CHARS],
                  flags=re.I).strip()
    if asr_source == "ASR-PHONE":
        text = re.sub(r"^\s*к\b[\s,:\-]*", "", text, flags=re.I).strip()
    if not text:
        return "", "Не расслышал вас, сэр. Повторите, пожалуйста.", None, None
    started = time.monotonic()
    action = _device_intent(text)
    if action is None and followup and dialog_memory.last_question().startswith("На какое время"):
        # A reply containing only a time can complete this exact pending command.
        candidate = re.fullmatch(r"(?:на )?(\d{1,2})[: ](\d{2})[.!]?", text, re.I)
        if candidate:
            hour, minute = map(int, candidate.groups())
            if hour < 24 and minute < 60:
                action = ("phone_alarm", {"hour": hour, "minute": minute})
    phone_action = None
    route_label = "TEXT"
    if action:
        name, arguments = action
        result = _execute_phone(name, arguments, text)
        answer = result
        rejected = result.casefold().startswith(
            ("не наш", "не пон", "отклон", "уточн", "неизвест", "некоррект", "пуст")
        )
        if not rejected and name != "phone_calendar":
            phone_action = {"tool": name, "arguments": arguments}
        route_label = "CLARIFY" if rejected else "FAST"
    elif re.search(r"^\s*(?:поставь|установи) будильник\b", text, re.I):
        answer = "На какое время поставить будильник, сэр? Скажите, например: «Поставь будильник на 07:30»."
        route_label = "CLARIFY"
    else:
        # Device commands are accepted only from explicit, deterministic phrases.
        # A model response or generic «да» cannot authorize a different action.
        session_brain = _PHONE_BRAIN.get() or copy(brain)
        session_brain.history = [{"role": "system", "content": DIALOG_PROMPT}] + dialog_memory.messages()
        try:
            answer, _ = session_brain.ask_with_tools(text, [], lambda *_: "")
        except Exception as exc:
            say(f"LLM: {type(exc).__name__}")
            answer = "Сейчас не удаётся получить ответ от модели, сэр."
        route_label = "FOLLOWUP" if followup else "QWEN"

    answer = _clean_answer(answer) or _clarify(text)
    if route_label == "CLARIFY" or ("?" in answer and phone_action is None):
        dialog_memory.set_question(answer)
    else:
        dialog_memory.set_question("")
    dialog_memory.remember("user", text)
    dialog_memory.remember("assistant", answer)
    elapsed = time.monotonic() - started
    request_log.log_request("phone", asr_source, text, route_label,
                            phone_action["tool"] if phone_action else "-", answer, elapsed)
    return text, answer, _render_audio(answer) if synthesize else None, phone_action


def handle_audio(raw: bytes, asr_text: str = "", followup: bool = False, *,
                 synthesize: bool = True) -> tuple[str, str, bytes | None, dict | None]:
    short_reply = followup and (
        asr_text.casefold() in {"да", "ок"} or re.fullmatch(r"\d{1,2}:\d{2}", asr_text)
    )
    if short_reply or (len(asr_text) >= 3 and re.search(r"[a-zа-яё]", asr_text, re.I)):
        return handle_text(asr_text, "ASR-PHONE", followup, synthesize=synthesize)
    if len(raw) > MAX_AUDIO_BYTES or len(raw) % 2 or len(raw) < 3200:
        return "", "Не расслышал команду. Повторите, пожалуйста.", None, None
    audio = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    with _AUDIO_LOCK:
        text = transcriber.transcribe(audio)
    return handle_text(text, "WHISPER", followup, synthesize=synthesize)


def _app_inventory(items: object) -> tuple[dict, ...]:
    if not isinstance(items, list):
        return ()
    result = []
    packages = set()
    for item in items[:MAX_APPS]:
        if not isinstance(item, dict):
            continue
        label, package = item.get("label"), item.get("package")
        if not isinstance(label, str) or not isinstance(package, str):
            continue
        label = " ".join(label.split())[:100]
        if not label or len(package) > 160 or not re.fullmatch(r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+", package):
            continue
        if package not in packages:
            packages.add(package)
            result.append({"label": label, "package": package})
    return tuple(result)


def _authorized(request, expected: object, legacy: bool = True) -> bool:
    if not isinstance(expected, str) or len(expected) < 24 or expected.startswith("replace-"):
        return False
    try:
        authorization = request.headers.get("Authorization", "")
    except LookupError:
        return False
    if authorization:
        scheme, _, supplied = authorization.partition(" ")
        if scheme.casefold() != "bearer":
            return False
    elif legacy:
        supplied = parse_qs(urlparse(request.path).query).get("token", [""])[0]
    else:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


async def handler(websocket) -> None:
    if not _authorized(websocket.request, cfg.get("server_token"), cfg.get("allow_legacy_query_token", True)):
        await websocket.close(1008, "authentication required")
        return
    dialog_memory.start_session()
    _PHONE_APPS.set(())
    _PHONE_BRAIN.set(copy(brain))
    audio = bytearray()
    try:
        async for message in websocket:
            if isinstance(message, bytes):
                if len(audio) + len(message) > MAX_AUDIO_BYTES:
                    await websocket.close(1009, "audio too long")
                    return
                audio.extend(message)
                continue
            if len(message) > 64_000:
                await websocket.close(1009, "message too long")
                return
            try:
                data = json.loads(message)
            except (ValueError, RecursionError):
                continue
            if not isinstance(data, dict):
                continue
            kind, followup = data.get("type"), data.get("followup") is True
            if kind == "hello":
                _PHONE_APPS.set(_app_inventory(data.get("apps")))
                continue
            if kind == "text":
                input_text = data.get("text")
                if not isinstance(input_text, str):
                    continue
                call = lambda: handle_text(input_text, "TEXT", followup, synthesize=False)
                audio.clear()
            elif kind == "end":
                audio_bytes = bytes(audio)
                audio.clear()
                asr_text = data.get("asr_text")
                asr_text = asr_text[:MAX_TEXT_CHARS].strip() if isinstance(asr_text, str) else ""
                call = lambda: handle_audio(audio_bytes, asr_text, followup, synthesize=False)
            else:
                continue
            try:
                def run_request():
                    result = call()
                    return result, bool(dialog_memory.last_question())
                (transcript, answer, _, phone_action), awaiting_reply = await asyncio.to_thread(run_request)
            except Exception as exc:
                say(f"Обработка запроса: {type(exc).__name__}")
                transcript, answer, phone_action, awaiting_reply = "", "Не удалось обработать запрос, сэр.", None, False
            payload = {"type": "answer", "transcript": transcript, "text": answer,
                       "awaiting_reply": phone_action is None and awaiting_reply}
            if phone_action:
                payload["action"] = phone_action
            # Send useful text and actions before the first TTS frame is ready.
            await websocket.send(json.dumps(payload, ensure_ascii=False))
            wav = await asyncio.to_thread(_render_audio, answer)
            if wav:
                await websocket.send(wav)
            await websocket.send('{"type":"done"}')
    except websockets.ConnectionClosed:
        pass


def _private_listen_host(host: object) -> bool:
    if host == "localhost":
        return True
    if not isinstance(host, str):
        return False
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    nets = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10") if addr.version == 4 else ("fc00::/7", "fe80::/10")
    return any(addr in ipaddress.ip_network(net) for net in nets)


async def serve_forever(host: str, port: int) -> None:
    async with websockets.serve(handler, host, port, max_size=MAX_AUDIO_BYTES, max_queue=8):
        await asyncio.Future()


def main() -> None:
    global cfg, brain, speaker, transcriber
    setup_logging()
    cfg = Config.load()
    host = cfg.get("server_host", "127.0.0.1")
    if not _private_listen_host(host):
        raise SystemExit("server_host: укажите loopback или конкретный частный IP, не 0.0.0.0")
    token = cfg.get("server_token", "")
    if not isinstance(token, str) or len(token) < 24 or token.startswith("replace-"):
        raise SystemExit("Задайте уникальный server_token длиной не менее 24 символов в config.json")
    APP_ALIASES.update(cfg.get("app_aliases", {}))
    say(f"=== Запуск сервера Марка (PID {__import__('os').getpid()}) ===")
    from mark.model_server import ensure_server
    model_child = ensure_server(cfg, log=say)
    try:
        brain = Brain(cfg)
        speaker = Speaker(cfg)
        transcriber = Transcriber(cfg)
        port = int(cfg.get("server_port", 8765))
        say(f"Сервер слушает ws://{host}:{port}/")
        asyncio.run(serve_forever(host, port))
    finally:
        if model_child is not None and model_child.poll() is None:
            model_child.terminate()


if __name__ == "__main__":
    main()
