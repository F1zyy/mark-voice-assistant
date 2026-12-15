"""Единый лог всех запросов Марка (телефон + ПК)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from mark.paths import local_file

LOG = local_file("requests.log", create=False)
MAX_BYTES = 5_000_000
BACKUPS = 5
_LOCK = threading.Lock()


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

    if os.environ.get("MARK_LOG_CONTENT") != "1":
        text = answer = "[выключено]"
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
        with _LOCK:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            _rotate()
            with LOG.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except Exception:
        pass


def log_error(source: str, text: str, error: str) -> None:
    log_request(source, "-", text, "ERROR", "-", error, 0.0)
