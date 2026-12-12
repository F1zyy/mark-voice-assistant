"""Локальный календарь: чтение .ics без интернета."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _folder() -> Path:
    path = Path(_cfg().get("calendar_dir", str(Path.home() / "Documents" / "MarkCalendar")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _parse_value(raw: str) -> datetime | None:
    value = raw.strip().rstrip("Z")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M", "%Y%m%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def load_events() -> list[dict]:
    events: list[dict] = []
    for path in sorted(_folder().glob("*.ics")):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for block in re.split(r"BEGIN:VEVENT", text)[1:]:
            body = block.split("END:VEVENT", 1)[0]
            fields: dict[str, str] = {}
            for line in body.splitlines():
                line = line.strip()
                if ":" in line:
                    key, value = line.split(":", 1)
                    fields[key.split(";")[0]] = value.strip()
            start = _parse_value(fields.get("DTSTART", ""))
            if not start:
                continue
            end = _parse_value(fields.get("DTEND", "")) if fields.get("DTEND") else None
            events.append(
                {
                    "title": fields.get("SUMMARY", "(без названия)"),
                    "start": start,
                    "end": end,
                    "location": fields.get("LOCATION", ""),
                    "source": path.name,
                }
            )
    return sorted(events, key=lambda item: item["start"])


def _fmt(event: dict) -> str:
    start = event["start"]
    text = f"{start.strftime('%H:%M')} {event['title']}"
    if event["location"]:
        text += f" ({event['location']})"
    return text


def list_for(day_offset: int = 0) -> str:
    events = load_events()
    today = datetime.now().date() + timedelta(days=day_offset)
    matched = [event for event in events if event["start"].date() == today]
    if not matched:
        label = "сегодня" if day_offset == 0 else "завтра" if day_offset == 1 else f"через {day_offset} дн."
        return f"На {label} событий нет"
    return " | ".join(_fmt(event) for event in matched)


def next_event() -> str:
    now = datetime.now()
    events = [event for event in load_events() if event["start"] >= now]
    if not events:
        return "Ближайших событий нет"
    event = events[0]
    day = "сегодня" if event["start"].date() == now.date() else event["start"].strftime("%d.%m")
    return f"Следующее событие {day} в {event['start'].strftime('%H:%M')}: {event['title']}"
