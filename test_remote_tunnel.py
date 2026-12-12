"""Проверка WebSocket через Cloudflare Tunnel (имитация телефона в дороге)."""

import asyncio
import json

import websockets

HOST = "7d333d2ec29df670-81-24-95-149.serveousercontent.com"
TOKEN = "P11nQjpufPq2TZOx9GNizk6lnUsiRtrdUmYpjyBa-yM"


async def main() -> None:
    uri = f"wss://{HOST}/?token={TOKEN}"
    print("connecting", uri)
    async with websockets.connect(uri, open_timeout=30) as ws:
        await ws.send(json.dumps({"type": "text", "text": "открой галерею"}, ensure_ascii=False))
        async for message in ws:
            if isinstance(message, bytes):
                continue
            data = json.loads(message)
            print(data)
            if data.get("type") == "done":
                break


if __name__ == "__main__":
    asyncio.run(main())
