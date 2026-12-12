"""Тестовый клиент сервера Марка (имитация телефона)."""

import asyncio
import json
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent


async def main() -> None:
    phrase = "Марк, открой блокнот"
    async with websockets.connect("ws://127.0.0.1:8765/?token=mark-2026") as ws:
        await ws.send(json.dumps({"type": "text", "text": phrase}, ensure_ascii=False))
        async for message in ws:
            if isinstance(message, bytes):
                out = ROOT / "models" / "server_answer.wav"
                out.write_bytes(message)
                print(f"WAV: {out}")
                continue
            data = json.loads(message)
            print(data)
            if data.get("type") == "done":
                break


if __name__ == "__main__":
    asyncio.run(main())
