"""Portable desktop contracts. No hardware, real windows, processes or model needed."""

import json
import sys
import threading
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from mark import model_server as brain_launcher
from mark.desktop import apps as desktop_apps
from mark.desktop import instance as desktop_instance
from mark.desktop import skills as skills


@pytest.mark.parametrize(("text", "expected"), [
    ("напомни мне Позвонить маме через 2 часа", ("add_reminder", {"when": "через 2 часа", "text": "Позвонить маме"})),
    ("Марк, напомни в 23:55 поставить песню на паузу", ("add_reminder", {"when": "в 23:55", "text": "поставить песню на паузу"})),
    ("добавь в заметки: Купи 2 кг. Яблок!", ("add_note", {"title": "Заметка", "text": "Купи 2 кг. Яблок!"})),
    ("поставь таймер на 4 минуты", ("add_reminder", {"when": "через 4 минуты", "text": "Таймер истёк"})),
    ("Марк, напечатай: Пауза. Открой ОК!", ("type_text", {"text": "Пауза. Открой ОК!"})),
    ("скопируй в буфер: https://p.example/A_B-v2?k=OK", ("write_clipboard", {"text": "https://p.example/A_B-v2?k=OK"})),
    ("открой файл Мой-Отчёт.pdf", ("open_path", {"path": "Мой-Отчёт.pdf"})),
    ("Марк, сделай тише только браузер", ("set_app_volume", {"app": "браузер", "direction": "down"})),
    ("заблокируй экран!", ("lock_screen", {})),
    ("не заблокируй экран", None),
    ("напомни, как сделать скриншот", None),
    ("закрой блокнот и открой Chrome", None),
    ("Расскажи, как закрыть калькулятор", None),
])
def test_literal_command_boundaries(text, expected):
    assert skills.parse_intent(text) == expected


def test_repeated_app_lookup_refreshes_after_atomic_change(tmp_path, monkeypatch):
    cfg = {"app_index": str(tmp_path / "list.json"), "aliases": {"Хром": "Google Chrome"}}
    index = Path(cfg["app_index"])
    item = {"name": "Google Chrome", "target": "chrome.exe", "args": ""}
    index.write_text(json.dumps([None, {}, item]), encoding="utf-8")
    read = Mock(wraps=desktop_apps.json.loads)
    monkeypatch.setattr(desktop_apps.json, "loads", read)
    for name in ("ХРОМ", "google chrome", "Google Chrome", "Google chome"):
        assert skills.resolve_app(name, cfg) == item
    assert read.call_count == 1
    updated = tmp_path / "replacement"
    updated.write_text("[]", encoding="utf-8")
    updated.replace(index)
    assert skills.resolve_app("Хром", cfg) is None
    assert read.call_count == 2


def test_desktop_skills_are_side_effect_free_in_dry_run(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Touched the desktop during dry-run")

    monkeypatch.setattr(skills, "_cfg", forbidden)
    monkeypatch.setattr(skills, "window_action", forbidden)
    monkeypatch.setattr(skills, "_media_key", forbidden)
    for tool in skills.TOOLS:
        assert "dry-run" in skills.execute_tool(tool["function"]["name"], {}, dry_run=True)


def test_close_requests_one_exact_window_and_never_terminates(monkeypatch, tmp_path):
    post = Mock()
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(PostMessage=post))
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 202)))
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(WM_CLOSE=16))
    windows = [
        desktop_apps.Window(9, 202, "notepad.exe", "Черновик"),
        desktop_apps.Window(10, 203, "notepad++.exe", "Ещё один черновик"),
    ]
    monkeypatch.setattr(desktop_apps, "visible_windows", lambda: windows)
    monkeypatch.setattr(desktop_apps.psutil, "process_iter", lambda *a: pytest.fail("Scanned all processes"))
    cfg = {"protected_processes": [], "app_index": str(tmp_path / "absent")}

    def close(name):
        return skills.execute_tool("close_app", {"app": name}, cfg)

    assert "Запросил" in close("Блокнот")
    post.assert_called_once_with(9, 16, 0, 0)
    post.reset_mock()
    assert "Не нашёл" in close("notep")
    windows.append(desktop_apps.Window(11, 202, "notepad.exe", "Второе окно"))
    assert "несколько" in close("Блокнот")
    windows[:] = [desktop_apps.Window(12, 202, "python.exe", "Editor")]
    assert "защищённое" in close("Editor")
    windows[:] = [desktop_apps.Window(13, 204, "notepad.exe", "Окно")]
    assert "изменилось" in close("Блокнот")
    post.assert_not_called()


def test_file_access_is_scoped_and_unambiguous(monkeypatch, tmp_path):
    roots = [tmp_path / "Documents", tmp_path / "Downloads"]
    for folder in roots:
        folder.mkdir()
        (folder / "test.txt").touch()
    (roots[0] / "tool.exe").touch()
    (tmp_path / "outside.txt").touch()
    opened = Mock()
    monkeypatch.setattr(skills.os, "startfile", opened, raising=False)

    def invoke(path):
        return skills.execute_tool("open_path", {"path": str(path)}, {"search_folders": roots})

    assert "несколько" in invoke("test.txt")
    assert "Не нашёл" in invoke(tmp_path / "outside.txt")
    assert "Не нашёл" in invoke("tool.exe")
    opened.assert_not_called()
    assert "Открыл" in invoke(roots[1] / "test.txt")
    assert "Открыл" in invoke("документы")
    assert opened.call_args_list == [call(str(roots[1] / "test.txt")), call(str(roots[0]))]


def test_volume_repetition_sets_mute_instead_of_toggling(monkeypatch):
    endpoint = Mock()
    audio = Mock()
    audio.GetSpeakers.return_value.EndpointVolume = endpoint
    monkeypatch.setattr(skills, "_audio_context", lambda: nullcontext(audio))
    for direction in ("mute", "mute", "unmute"):
        skills.execute_tool("set_volume", {"direction": direction}, {})
    assert endpoint.SetMute.call_args_list == [call(1, None), call(1, None), call(0, None)]


def test_low_memory_launcher_reads_json_not_bat_substrings(tmp_path, monkeypatch):
    monkeypatch.setattr(brain_launcher, "ROOT", tmp_path)
    for name in ("EXE", "MODEL"):
        path = tmp_path / name
        path.touch()
        monkeypatch.setattr(brain_launcher, name, path)
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(brain_launcher.subprocess, "run", run)
    for enabled, ctx, parallel in [(True, "4096", "1"), (False, "8192", "4")]:
        (tmp_path / "config.json").write_text(json.dumps({"low_memory": enabled}), encoding="utf-8-sig")
        assert brain_launcher.main() == 0
        args = run.call_args.args[0]
        assert args[args.index("--ctx-size") + 1] == ctx
        assert args[args.index("--parallel") + 1] == parallel
    (tmp_path / "config.json").write_text('{"low_memory": "false"}', encoding="utf-8")
    assert brain_launcher.main() == 1
    assert run.call_count == 2


def test_desktop_stop_signals_only_the_local_daemon(monkeypatch):
    api = Mock()
    api.GetLastError.side_effect = [0, 183]
    event = Mock(EVENT_MODIFY_STATE=2, WAIT_OBJECT_0=0)
    signal = threading.Event()
    event.WaitForSingleObject.side_effect = lambda *a: 0 if signal.wait(2) else 1
    event.SetEvent.side_effect = lambda *_: signal.set()
    monkeypatch.setattr(desktop_instance, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(desktop_instance, "_handle", None)
    monkeypatch.setitem(sys.modules, "win32event", event)
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    monkeypatch.setitem(sys.modules, "winerror", SimpleNamespace(ERROR_ALREADY_EXISTS=183))
    stop = threading.Event()
    assert desktop_instance.start_instance(stop)
    assert not desktop_instance.start_instance(stop)
    assert not stop.is_set()
    assert desktop_instance.request_stop()
    assert stop.wait(1)
    event.OpenEvent.assert_called_once_with(2, False, event.CreateEvent.call_args.args[-1])


def test_reminders_keep_corrupt_rows_and_only_pop_due(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from mark.data import reminders as reminders

    path = tmp_path / "reminders.json"
    monkeypatch.setattr(reminders, "DATA", path)
    now = datetime.now(timezone.utc)
    ready = {"text": "Первое", "due": (now - timedelta(minutes=1)).isoformat()}
    later = {"text": "Второе", "due": (now + timedelta(hours=1)).isoformat()}
    path.write_text(json.dumps([None, {}, ready, later]), encoding="utf-8")
    assert reminders.pop_due() == [ready]
    assert reminders.pop_due() == []
    assert "Второе" in reminders.list_reminders()
    assert json.loads(path.read_text(encoding="utf-8")) == [None, {}, later]
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        reminders.add_reminder("Новое", "через минуту")
    assert path.read_text(encoding="utf-8") == "{"


def test_reminders_validate_time_and_cancel_without_deleting_duplicates(tmp_path, monkeypatch):
    from mark.data import reminders as reminders

    path = tmp_path / "reminders.json"
    monkeypatch.setattr(reminders, "DATA", path)
    assert reminders.parse_when("через 5 дней") is not None
    assert reminders.parse_when("через 1 день") is not None
    assert reminders.parse_when("в 26:90") is None
    assert reminders.parse_when("через 99999999 недель") is None
    assert reminders.parse_when("через 0 секунд") is None
    reminders.add_reminder("Купить хлеб", "завтра в 09:00")
    reminders.add_reminder("Купить хлеб", "завтра в 18:30")
    assert "несколько" in reminders.cancel_reminder("хлеб")
    assert "Не нашёл" in reminders.cancel_reminder("хлев")
    assert "Отменил" in reminders.cancel_reminder("хлеб в 9:00")
    assert "18:30" in reminders.list_reminders()
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 1


def test_builtin_launch_uses_windows_directories(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"D:\Windows")
    assert skills.resolve_app("блокнот", {})["target"] == r"D:\Windows\System32\notepad.exe"
    assert skills.resolve_app("проводник", {})["target"] == r"D:\Windows\explorer.exe"
    assert skills.resolve_app("настройки", {})["target"] == "ms-settings:"
