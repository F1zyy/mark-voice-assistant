"""Offline contracts for dialogue, model transport and tool dispatch."""

import asyncio
import json
from unittest.mock import Mock, patch

import pytest
import requests

from mark import dialog as dialog_memory
from mark.core import Brain, Config, DEFAULT_CONFIG


TOOLS = [
    {"type": "function", "function": {
        "name": "system_info",
        "parameters": {
            "properties": {"kind": {"type": "string", "enum": ["time", "date"]}},
            "required": ["kind"],
        },
    }},
    {"type": "function", "function": {
        "name": "search_notes",
        "parameters": {"properties": {"query": {"type": "string"}}, "required": ["query"]},
    }},
]


@pytest.fixture
def brain():
    return Brain(Config(DEFAULT_CONFIG, lm_model="offline"))


def tool_call(name="system_info", arguments='{"kind":"time"}'):
    return {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def response(message=None, *, status=200, lines=None, reason="stop"):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps({"choices": [{"message": message, "finish_reason": reason}]}).encode()
    result._content_consumed = True
    if lines is not None:
        result.iter_lines = Mock(return_value=iter(lines))
    return result


def event(delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]})


def test_dialog_keeps_latest_complete_turns(brain):
    with patch.object(brain, "_post", return_value={"content": "ответ"}):
        for number in range(13):
            brain.ask(f"вопрос {number}")
    assert brain.history[0]["role"] == "system"
    assert [entry["content"] for entry in brain.history[1::2]] == [
        f"вопрос {i}" for i in range(6, 13)
    ]
    assert [entry["role"] for entry in brain.history[1:]] == ["user", "assistant"] * 7


def test_independent_websocket_contexts_and_worker_threads():
    async def client(label):
        dialog_memory.start_session()
        await asyncio.to_thread(dialog_memory.remember, "user", label)
        await asyncio.to_thread(dialog_memory.set_question, f"{label}?")
        await asyncio.sleep(0)
        assert dialog_memory.messages() == [{"role": "user", "content": label}]
        assert dialog_memory.last_question() == f"{label}?"
        await asyncio.to_thread(dialog_memory.clear)
        assert not dialog_memory.last_question() and not dialog_memory.messages()

    async def run():
        await asyncio.gather(client("А"), client("Б"))

    asyncio.run(run())


def test_confirmation_is_exact_and_expires():
    dialog_memory.start_session()
    with patch("mark.dialog.time.monotonic", side_effect=[2, 11.99, 12]):
        dialog_memory.set_question("Точно?")
        assert dialog_memory.last_question()
        assert not dialog_memory.last_question()
    assert dialog_memory.is_confirmation("Да.")
    for text in ("когда", "да, не надо", "нет", "да?", "открой", "конечно нет"):
        assert not dialog_memory.is_confirmation(text)


def test_tool_result_not_replayed_or_rewritten_by_model(brain):
    executor = Mock(return_value="Отклонено: действие не подтверждено")
    with patch.object(brain, "_post", return_value=tool_call()) as post:
        answer, actions = brain.ask_with_tools("время", TOOLS, executor)
    executor.assert_called_once_with("system_info", {"kind": "time"})
    assert post.call_count == len(actions) == 1
    assert answer == actions[0]["result"] == executor.return_value


@pytest.mark.parametrize("message", [
    tool_call("unknown"),
    tool_call(arguments="{"),
    tool_call(arguments="[]"),
    tool_call(arguments='{"kind":"time","kind":"date"}'),
    tool_call(arguments='{"kind":"invalid"}'),
    tool_call(arguments={"kind": True}),
    tool_call(arguments={"kind": "time", "extra": 1}),
    tool_call("search_notes", "{}"),
    tool_call("search_notes", '{"query":" "}'),
    {"tool_calls": tool_call()["tool_calls"] * 2},
    {"content": 'system_info{"kind":"time"}'},
])
def test_bad_calls_never_execute_or_claim_success(brain, message):
    executor = Mock()
    with patch.object(brain, "_post", return_value=message):
        answer, actions = brain.ask_with_tools("команда", TOOLS, executor)
    executor.assert_not_called()
    assert not actions and "Уточните" in answer


def test_note_summary_cannot_dispatch_another_tool(brain):
    executor = Mock(return_value="Дача.md: " + "текст " * 90)
    with patch.object(brain, "_post", side_effect=[
        tool_call("search_notes", '{"query":"дача"}'), tool_call(),
    ]) as post:
        answer, actions = brain.ask_with_tools("Что я писал про дачу?", TOOLS, executor)
    executor.assert_called_once_with("search_notes", {"query": "дача"})
    assert answer == executor.return_value[:300] and len(actions) == 1
    assert post.call_count == 2 and "tools" not in post.call_args.kwargs
    query = post.call_args.args[0]
    assert query[-2]["tool_calls"][0]["id"] == query[-1]["tool_call_id"]


def test_incompatible_qwen_flags_retried_once_without_losing_tools(brain):
    with patch("requests.post", side_effect=[
        response(status=400), response(tool_call()), response(tool_call()),
    ]) as post:
        for i in range(2):
            brain.ask_with_tools(str(i), TOOLS, lambda *_: "Двенадцать")
    payloads = [call.kwargs["json"] for call in post.call_args_list]
    assert [p.get("enable_thinking") for p in payloads] == [False, None, None]
    assert all(p["tools"] == TOOLS for p in payloads)
    assert all(call.kwargs["allow_redirects"] is False for call in post.call_args_list)


def test_stream_speaks_visible_sentences_once_as_they_arrive(brain):
    spoken = []

    def stream(*args):
        yield {"content": "<thi"}
        yield {"content": "nk>Не читать. Скрыто."}
        assert not spoken
        yield {"content": "</think> Раз. Два! Три? "}
        assert spoken == ["Раз.", "Два!", "Три?"]
        yield {"content": "Хвост<think>Без закрытия. "}

    with patch.object(brain, "_stream_deltas", stream):
        answer, actions = brain.ask_stream_with_tools("тест", TOOLS, None, spoken.append)
    assert spoken == ["Раз.", "Два!", "Три?", "Хвост"]
    assert answer == " ".join(spoken) and not actions
    assert brain._clean("<think>скрыто</think>") == ""


def test_complete_streamed_function_only_once(brain):
    executor, spoken = Mock(return_value="Сейчас полдень."), []
    lines = [
        event(tool_call("system_", '{"kind":')), event(tool_call("info", '"time"}')),
        "data: [DONE]",
    ]
    with patch("requests.post", return_value=response(lines=lines)) as post:
        answer, actions = brain.ask_stream_with_tools("время", TOOLS, executor, spoken.append)
    executor.assert_called_once_with("system_info", {"kind": "time"})
    assert post.call_count == len(actions) == 1
    assert spoken == [answer] == [executor.return_value]


@pytest.mark.parametrize("tail", [[], ["data: {bad json"], [event(tool_call())]])
def test_broken_stream_never_replays_or_executes(brain, tail):
    executor, spoken = Mock(), []
    with patch("requests.post", return_value=response(lines=[
        event({"content": "Первое. Ещё"}), *tail,
    ])) as post:
        answer, actions = brain.ask_stream_with_tools("тест", TOOLS, executor, spoken.append)
    assert post.call_count == 1 and not actions
    executor.assert_not_called()
    assert answer == " ".join(spoken) and answer.count("Первое.") == 1 and "прервался" in answer


def test_stream_fallback_only_before_output_and_not_on_timeout(brain):
    with patch("requests.post", side_effect=[
        response(status=406), response({"content": "Обычный ответ"}),
    ]) as post:
        answer, actions = brain.ask_stream_with_tools("тест", [], None, lambda _: None)
    assert [c.kwargs["stream"] for c in post.call_args_list] == [True, False]
    assert answer == "Обычный ответ" and not actions
    with patch("requests.post", side_effect=requests.exceptions.Timeout) as post:
        with pytest.raises(RuntimeError, match="вовремя"):
            brain.ask_stream_with_tools("тест", [], None, lambda _: None)
    assert post.call_count == 1


def test_incomplete_nonstreamed_tool_rejected(brain):
    executor = Mock()
    with patch("requests.post", return_value=response(tool_call(), reason="length")):
        with pytest.raises(RuntimeError, match="незавершённый"):
            brain.ask_with_tools("время", TOOLS, executor)
    executor.assert_not_called()


@pytest.mark.parametrize("deltas", [
    [{"tool_calls": [{"index": "bad"}]}],
    [{"tool_calls": [dict(tool_call()["tool_calls"][0], index=1)]}],
    [{"tool_calls": [dict(tool_call()["tool_calls"][0], id="first")]},
     {"tool_calls": [{"id": "second"}]}],
])
def test_ambiguous_stream_never_retried_or_dispatched(brain, deltas):
    executor, spoken = Mock(), []
    lines = [*map(event, deltas), "data: [DONE]"]
    with patch("requests.post", return_value=response(tool_call(), lines=lines)) as post:
        answer, actions = brain.ask_stream_with_tools("тест", TOOLS, executor, spoken.append)
    executor.assert_not_called()
    assert post.call_count == 1 and not actions and spoken == [answer]
    assert "прервался" in answer
