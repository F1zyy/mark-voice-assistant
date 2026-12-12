"""Единый лог всех запросов Марка (телефон + ПК)."""

from __future__ import annotations

import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "requests.log"
MAX_BYTES = 5_000_000
BACKUPS = 5


def _rotate() -> None:
    try:
        if not LOG.exists() or LOG.stat().st_size < MAX_BYTES:
            return
        for index in range(BACKUPS - 1, 0, -1):
            source = LOG.with_suffix(f".log.{index}")
            target = LOG.with_suffix(f".log.{index + 1}")
            if source.exists():
                source.replace(target)
        LOG.replace(LOG.with_suffix(".log.1"))
    except Exception:
        pass


def log_request(
    source: str,
    asr: str,
    text: str,
    route: str,
    tool: str,
    answer: str,
    elapsed: float,
) -> None:
    def clean(value: object) -> str:
        return str(value).replace("|", "/").replace("\n", " ").strip()

    line = " | ".join(
        [
            time.strftime("%Y-%m-%d %H:%M:%S"),
            clean(source),
            clean(asr),
            clean(text),
            clean(route),
            clean(tool),
            clean(answer),
            f"{elapsed:.2f}s",
        ]
    )
    try:
        _rotate()
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


def log_error(source: str, text: str, error: str) -> None:
    log_request(source, "-", text, "ERROR", "-", error, 0.0)
