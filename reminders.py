"""Локальные напоминания и таймеры Марка."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path

from rapidfuzz import fuzz, process

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "reminders.json"
_LOCK = threading.Lock()


def _load() -> list[dict]:
    try:
        return json.loads(DATA.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    DATA.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_when(raw: str) -> datetime | None:
    """Понять «через 10 минут», «в 18:30», «завтра в 9:00», ISO-строку."""
    text = (raw or "").strip().lower()
    now = datetime.now()

    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass

    match = re.search(r"через\s+(\d+)\s*(секунд|минут|час|дня|день|недел)", text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if unit.startswith("секунд"):
            delta = timedelta(seconds=amount)
        elif unit.startswith("минут"):
            delta = timedelta(minutes=amount)
        elif unit.startswith("час"):
            delta = timedelta(hours=amount)
        elif unit.startswith("дн") or unit.startswith("нед"):
            delta = timedelta(days=amount * (7 if unit.startswith("нед") else 1))
        else:
            return None
        return now + delta

    match = re.search(r"(?:в|на)\s+(\d{1,2}):(\d{2})", text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        tomorrow = "завтра" in text
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if tomorrow or target <= now:
            target += timedelta(days=1)
        return target

    if "через минуту" in text:
        return now + timedelta(minutes=1)
    return None


def _human(moment: datetime) -> str:
    return moment.strftime("%H:%M %d.%m.%Y")


def add_reminder(text: str, when: str) -> str:
    text = (text or "").strip()
    moment = parse_when(when)
    if not moment:
        return "Не понял время. Скажите, например: через 10 минут или в 18:30."
    if not text:
        return "Не расслышал, о чём напомнить."
    with _LOCK:
        items = _load()
        items.append(
            {
                "id": int(moment.timestamp()),
                "text": text,
                "due": moment.isoformat(),
                "created": datetime.now().isoformat(),
            }
        )
        _save(items)
    return f"Напомню в {_human(moment)}: {text}"


def list_reminders() -> str:
    with _LOCK:
        items = sorted(_load(), key=lambda item: item.get("due", ""))
    future = [item for item in items if datetime.fromisoformat(item["due"]) > datetime.now()]
    if not future:
        return "Напоминаний пока нет."
    return "\n".join(f"{_human(datetime.fromisoformat(item['due']))}: {item['text']}" for item in future[:10])


def cancel_reminder(query: str) -> str:
    with _LOCK:
        items = _load()
        if not items:
            return "Напоминаний пока нет."
        names = [item["text"] for item in items]
        match = process.extractOne(query, names, scorer=fuzz.WRatio, score_cutoff=45)
        if not match:
            return f"Не нашёл напоминание «{query}»."
        items = [item for item in items if item["text"] != match[0]]
        _save(items)
    return f"Отменил напоминание: {match[0]}"


def pop_due() -> list[dict]:
    now = datetime.now()
    with _LOCK:
        items = _load()
        due = [item for item in items if datetime.fromisoformat(item["due"]) <= now]
        if not due:
            return []
        _save([item for item in items if item not in due])
    return due
