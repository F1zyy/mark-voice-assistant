"""Explicit manual WebSocket diagnostics; never run as part of the test suite."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from mark.paths import ROOT, diagnostic_file, local_file


def connection_options(remote: bool) -> tuple[str, dict]:
    """Only explicit remote opt-in may send a test token off the local machine."""
    if remote:
        url = os.environ.get("MARK_TEST_URL", "")
        token = os.environ.get("MARK_TEST_TOKEN", "")
        parsed = urlsplit(url)
        if (parsed.scheme != "wss" or not parsed.hostname or parsed.query
                or parsed.fragment or parsed.username is not None):
            raise ValueError("Укажите MARK_TEST_URL (wss:// без логина, параметров и токена).")
    else:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        url = f'ws://127.0.0.1:{int(cfg.get("server_port", 8765))}/'
        token = cfg.get("server_token", "")
    if (not isinstance(token, str) or len(token) < 24 or not token.isascii()
            or not token.isprintable() or token.strip() != token or token.startswith("replace-")):
        raise ValueError("Не задан корректный тестовый токен.")
    # Explicit host prevents cross-origin redirects with our Authorization header.
    return url, {
        "additional_headers": {"Authorization": f"Bearer {token}"},
        "host": urlsplit(url).hostname,
        "proxy": None,
        "open_timeout": 15,
        "max_size": 8_000_000,
    }


def _apps() -> list[dict]:
    source = local_file("phone_apps.txt", root=ROOT, create=False)
    if not source.exists():
        return []
    return [
        {"label": label, "package": package}
        for line in source.read_text(encoding="utf-8").splitlines()
        for label, separator, package in [line.partition(" | ")]
        if separator
    ]


def _pcm() -> bytes:
    import numpy as np
    from mark.audio.capture import read_audio

    audio = read_audio(diagnostic_file("test_voice.wav", root=ROOT))
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


async def _reply(ws, save_audio: bool) -> None:
    async with asyncio.timeout(90):
        while True:
            message = await ws.recv()
            if isinstance(message, bytes):
                print("WAV bytes:", len(message))
                if save_audio:
                    target = diagnostic_file("server_answer.wav", output=True, root=ROOT)
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(message)
                continue
            data = json.loads(message)
            if data.get("type") == "done":
                return
            print(data)


async def _probe(messages, *, remote=False, audio=False, save_audio=False):
    import websockets

    url, options = connection_options(remote)
    async with websockets.connect(url, **options) as ws:
        if not remote:
            await ws.send(json.dumps({"type": "hello", "apps": _apps()}, ensure_ascii=False))
        if audio:
            await ws.send(_pcm())
        for data in messages:
            await ws.send(json.dumps(data, ensure_ascii=False))
            await _reply(ws, save_audio)


def run(messages: list[dict], **options) -> None:
    parser = argparse.ArgumentParser(description="Ручная проверка на выделенном тестовом сервере.")
    parser.add_argument("--live", action="store_true", required=True,
                        help="Разрешить реальное подключение и отправку команд.")
    parser.parse_args()
    asyncio.run(_probe(messages, **options))


def text_messages(*phrases: str) -> list[dict]:
    return [{"type": "text", "text": phrase} for phrase in phrases]
