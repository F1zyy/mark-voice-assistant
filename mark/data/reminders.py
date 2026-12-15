"""Локальные напоминания и таймеры Марка."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from mark.paths import local_file

DATA = local_file("reminders.json", create=False)
_LOCK = threading.Lock()
_UNITS = {
    "секунда": 1, "секунду": 1, "секунды": 1, "секунд": 1,
    "минута": 60, "минуту": 60, "минуты": 60, "минут": 60,
    "час": 3600, "часа": 3600, "часов": 3600,
    "день": 86400, "дня": 86400, "дней": 86400,
    "неделя": 604800, "неделю": 604800, "недели": 604800, "недель": 604800,
}
DURATION = r"\d{1,8}\s*(?:" + "|".join(_UNITS) + r")"
WHEN = rf"(?:через\s+(?:{DURATION}|минуту)|(?:завтра\s+)?(?:в|на)\s+\d{{1,2}}:\d{{2}})"


@lru_cache(maxsize=1)
def _read(path: Path, stamp: tuple) -> list:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("Повреждён список напоминаний; исходный файл сохранён")
    return data


def _load() -> list:
    try:
        stat = DATA.stat()
    except FileNotFoundError:
        return []
    # Poll the file signature, not its complete JSON, while the schedule is idle.
    return list(_read(DATA, (stat.st_mtime_ns, stat.st_size, stat.st_ino)))


def _save(items: list) -> None:
    DATA.parent.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(mode="w", dir=DATA.parent, encoding="utf-8", delete=False)
    tmp = Path(output.name)
    try:
        with output:
            json.dump(items, output, ensure_ascii=False, indent=2)
        tmp.replace(DATA)
        _read.cache_clear()
    finally:
        tmp.unlink(missing_ok=True)


def _local_time(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is not None:
        return parsed.astimezone().replace(tzinfo=None)
    return parsed


def _due(item) -> datetime | None:
    # Preserve malformed historical records without blocking other reminders.
    if not isinstance(item, dict) or not isinstance(item.get("text"), str):
        return None
    try:
        return _local_time(item["due"])
    except (TypeError, KeyError, ValueError, OverflowError):
        return None


def parse_when(raw: str) -> datetime | None:
    """Понять «через 10 минут», «в 18:30», «завтра в 9:00», ISO-строку."""
    text = (raw or "").strip().lower()
    now = datetime.now()

    try:
        return _local_time(text.upper())
    except (ValueError, OverflowError):
        pass

    match = re.fullmatch(r"через\s+(\d{1,8})\s*(\w+)", text)
    if match and match[2] in _UNITS:
        amount = int(match[1])
        seconds = _UNITS[match[2]]
        if amount <= 0:
            return None
        try:
            return now + timedelta(seconds=amount * seconds)
        except OverflowError:
            return None

    match = re.fullmatch(r"(?:завтра\s+)?(?:в|на)\s+(\d{1,2}):(\d{2})", text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour >= 24 or minute >= 60:
            return None
        tomorrow = "завтра" in text
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if tomorrow or target <= now:
            target += timedelta(days=1)
        return target

    if text == "через минуту":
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
    now = datetime.now()
    with _LOCK:
        future = sorted(
            (moment, item["text"]) for item in _load()
            if (moment := _due(item)) is not None and moment > now
        )
    if not future:
        return "Напоминаний пока нет."
    return "\n".join(f"{_human(moment)}: {text}" for moment, text in future[:10])


def cancel_reminder(query: str) -> str:
    query = query.strip().rstrip(".!?").casefold()
    if not query:
        return "Уточните, какое напоминание отменить."
    with _LOCK:
        items = _load()
        if not items:
            return "Напоминаний пока нет."
        # Never silently remove several equal reminders or the closest unrelated one.
        names = {i: item["text"].casefold() for i, item in enumerate(items) if _due(item)}
        matches = [i for i, name in names.items() if query == name]
        if not matches:
            at = re.search(r"\s+в\s+(\d{1,2}:\d{2})$", query)
            words = query[:at.start()] if at else query
            matches = [
                i for i, name in names.items()
                if re.search(r"(?<!\w)" + re.escape(words) + r"(?!\w)", name)
                and (not at or _due(items[i]).strftime("%H:%M") == at[1].zfill(5))
            ]
        if not matches:
            return f"Не нашёл напоминание «{query}»."
        if len(matches) > 1:
            return "Нашёл несколько напоминаний. Уточните название и время."
        removed = items.pop(matches[0])
        _save(items)
    return f"Отменил напоминание: {removed['text']}"


def pop_due() -> list[dict]:
    now = datetime.now()
    with _LOCK:
        due, pending = [], []
        for item in _load():
            moment = _due(item)
            if moment is not None and moment <= now:
                due.append(item)
            else:
                pending.append(item)
        if due:
            _save(pending)
        return due
