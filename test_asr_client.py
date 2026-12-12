"""Имитация телефона: конец фразы с текстом от телефонного ASR."""

import asyncio
import json
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent


async def main() -> None:
    async with websockets.connect("ws://127.0.0.1:8765/?token=mark-2026") as ws:
        apps = []
        source = ROOT / "phone_apps.txt"
        if source.exists():
            for line in source.read_text(encoding="utf-8").splitlines():
                if " | " in line:
                    label, package = line.split(" | ", 1)
                    apps.append({"label": label, "package": package})
        await ws.send(json.dumps({"type": "hello", "apps": apps}, ensure_ascii=False))
        for phrase in (
            "сделай громче",
            "включи фонарик",
            "открой настройки",
        ):
            await ws.send(
                json.dumps({"type": "end", "asr_text": phrase}, ensure_ascii=False)
            )
            async for message in ws:
                if isinstance(message, bytes):
                    continue
                print(phrase, "->", json.loads(message))
                if json.loads(message).get("type") == "done":
                    break


if __name__ == "__main__":
    asyncio.run(main())
