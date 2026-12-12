"""Тест голосового пути:PCM с телефона -> ответ."""

import asyncio
import json
from pathlib import Path

import numpy as np
import soundfile as sf
import websockets

ROOT = Path(__file__).resolve().parent


async def main() -> None:
    audio, _ = sf.read(str(ROOT / "models" / "test_voice.wav"), dtype="float32")
    raw = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    async with websockets.connect("ws://127.0.0.1:8765/?token=mark-2026") as ws:
        await ws.send(raw)
        await ws.send(json.dumps({"type": "end"}))
        async for message in ws:
            if isinstance(message, bytes):
                print("WAV bytes:", len(message))
                continue
            data = json.loads(message)
            print(data)
            if data.get("type") == "done":
                break


if __name__ == "__main__":
    asyncio.run(main())
