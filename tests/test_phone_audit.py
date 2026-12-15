"""Offline behavior checks for the real server handler, no models or device."""
import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

from mark import dialog as dialog_memory
from mark.phone import server as server

TOKEN = "in-memory-test-value-only-long-enough"
_REAL_LOG_REQUEST = server.request_log.log_request


class Brain:
    def ask_with_tools(self, text, tools, executor):
        assert tools == []
        assert not any(item["role"] == "user" and item["content"] == text for item in self.history)
        assert not any("секрет" in item["content"] for item in self.history)
        return ("Уточните, сэр?" if text == "вопрос" else "Ответ модели", [])


class Socket:
    remote_address = ("127.0.0.1", 1)

    def __init__(self, inbound, *, path="/", headers=None):
        self.request = SimpleNamespace(path=path, headers=headers if headers is not None else {
            "Authorization": "Bearer " + TOKEN
        })
        self.inbound = iter(inbound)
        self.sent = []
        self.closed = None

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0)
        try:
            msg = next(self.inbound)
        except StopIteration:
            raise StopAsyncIteration
        return json.dumps(msg) if not isinstance(msg, bytes) else msg

    async def send(self, value):
        self.sent.append(json.loads(value) if isinstance(value, str) else value)

    async def close(self, code, reason):
        self.closed = code, reason


@pytest.fixture(autouse=True)
def components(monkeypatch):
    monkeypatch.setattr(server, "cfg", {"server_token": TOKEN, "wake_word": "Марк"}, raising=False)
    monkeypatch.setattr(server, "brain", Brain(), raising=False)
    monkeypatch.setattr(server, "speaker", SimpleNamespace(synthesize_bytes=lambda text: b"wav"), raising=False)
    monkeypatch.setattr(server.request_log, "log_request", lambda *_: None)
    dialog_memory.start_session()


def test_auth_rejects_bad_bearer_even_with_valid_legacy_query():
    socket = Socket([], path="/?token=" + TOKEN, headers={"Authorization": "Bearer bad"})
    asyncio.run(server.handler(socket))
    assert socket.closed[0] == 1008
    socket = Socket([], path="/?token=" + TOKEN, headers={})
    assert server._authorized(socket.request, TOKEN)
    assert not server._authorized(socket.request, TOKEN, legacy=False)


def test_dialog_reply_followup_and_json_audio_done_order():
    socket = Socket([{"type": "text", "text": "поставь будильник"},
                     {"type": "end", "asr_text": "на 07:30", "followup": True},
                     {"type": "text", "text": "вопрос"}])
    asyncio.run(server.handler(socket))
    assert socket.sent[0]["awaiting_reply"] is True
    assert socket.sent[1:3] == [b"wav", {"type": "done"}]
    assert socket.sent[3]["action"]["arguments"]["hour"] == 7
    assert socket.sent[3]["awaiting_reply"] is False
    assert socket.sent[6]["awaiting_reply"] is True


def test_clients_are_isolated_and_not_actionable_on_generic_confirmation():
    a = Socket([{"type": "hello", "apps": [None, {"label":"Калькулятор", "package":"demo.calc"}]},
                {"type": "text", "text": "открой Калькулятор"},
                {"type": "text", "text": "поставь будильник"}])
    b = Socket([{"type": "text", "text": "открой Калькулятор"},
                {"type": "text", "text": "да", "followup": True},
                {"type": "end", "asr_text": "на 08:00", "followup": True}])

    async def run():
        await asyncio.gather(server.handler(a), server.handler(b))

    asyncio.run(run())
    assert a.sent[0]["action"]["arguments"]["package"] == "demo.calc"
    assert all("action" not in msg for msg in b.sent if isinstance(msg, dict))


@pytest.mark.parametrize("text", ["не включай музыку", "когда включи музыку", "да", "поставь будильник",
                                "поставь будильник на 26:00", "открой браузер и включи звук"])
def test_ambiguous_or_negative_text_never_controls_phone(text):
    assert server._device_intent(text) is None
    assert server.handle_text(text, synthesize=False)[-1] is None


def test_pcm_decoding_and_limit(monkeypatch):
    called = []
    def transcribe(audio):
        called.append(audio)
        return "включи фонарик"
    monkeypatch.setattr(server, "transcriber", SimpleNamespace(transcribe=transcribe), raising=False)
    raw = np.tile(np.array([32767, -32768], dtype="<i2"), 1000).tobytes()
    socket = Socket([raw, {"type": "end"}])
    asyncio.run(server.handler(socket))
    assert len(called) == 1
    assert called[0].dtype == np.float32
    assert called[0][1] == -1.0
    assert socket.sent[0]["action"]["tool"] == "phone_torch"
    big = Socket([b"x" * (server.MAX_AUDIO_BYTES + 1)])
    asyncio.run(server.handler(big))
    assert big.closed[0] == 1009


def test_private_request_log_redacts_content_by_default(monkeypatch, tmp_path):
    log = tmp_path / "requests.log"
    monkeypatch.setattr(server.request_log, "LOG", log)
    monkeypatch.delenv("MARK_LOG_CONTENT", raising=False)
    _REAL_LOG_REQUEST("phone", "TEXT", "личная фраза", "QWEN", "-", "личный ответ", 1.0)
    data = log.read_text(encoding="utf-8")
    assert "QWEN" in data and "1.00s" in data
    assert "личная" not in data and "личный" not in data


def test_text_is_sent_before_synthesis(monkeypatch):
    socket = Socket([{"type": "text", "text": "вопрос"}])
    def synthesize(text):
        assert socket.sent[0]["text"] == text
        return b"wav"
    monkeypatch.setattr(server, "speaker", SimpleNamespace(synthesize_bytes=synthesize))
    asyncio.run(server.handler(socket))
    assert socket.sent[-2:] == [b"wav", {"type": "done"}]


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "example.com", "8.8.8.8", None])
def test_plain_server_rejects_wildcard_and_public_listeners(host):
    assert not server._private_listen_host(host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "100.93.0.42", "192.168.3.8", "fd00::1"])
def test_plain_server_accepts_local_and_tailnet_addresses(host):
    assert server._private_listen_host(host)
