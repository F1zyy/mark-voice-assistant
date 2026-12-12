"""Универсальные действия Марка на ПК.

Приложения ищутся по локальному индексу (app_index.json) нечётким поиском.
Ограничения — только технические: нельзя убить системные процессы, от которых
зависит сама Windows. Всё остальное разрешено.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shlex
import subprocess
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import psutil
from rapidfuzz import fuzz, process
from PIL import ImageGrab

ROOT = Path(__file__).resolve().parent

HWND_BROADCAST = 0xFFFF
WM_APPCOMMAND = 0x0319
APPCOMMAND_VOLUME_MUTE = 8
APPCOMMAND_VOLUME_DOWN = 9
APPCOMMAND_VOLUME_UP = 10
APPCOMMAND_MEDIA_NEXTTRACK = 11
APPCOMMAND_MEDIA_PREVIOUSTRACK = 12
APPCOMMAND_MEDIA_STOP = 13
APPCOMMAND_MEDIA_PLAY_PAUSE = 14

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Открыть любое приложение по названию. Понимает русские названия и опечатки: настройки, дотка, хром и т.п.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Название приложения, как сказал пользователь"}
                },
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "minimize_app",
            "description": "Свернуть приложение в трей/панель задач, не закрывая его",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Название приложения или окна"}
                },
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Закрыть приложение по названию или названию окна",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Название приложения или окна"}
                },
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_volume",
            "description": "Изменить общую громкость ПК",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["up", "down", "mute", "unmute"]}
                },
                "required": ["direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "media_control",
            "description": "Управление музыкой и видео: пауза, продолжить, следующая, предыдущая, стоп",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play_pause", "next", "previous", "stop"],
                    }
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_app_volume",
            "description": "Изменить громкость конкретного приложения, например сделать тише только браузер",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Название приложения"},
                    "direction": {"type": "string", "enum": ["up", "down", "mute", "unmute"]},
                },
                "required": ["app", "direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_path",
            "description": "Открыть файл или папку по имени",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Имя файла/папки или полный путь"}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lock_screen",
            "description": "Заблокировать экран ПК",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "Сделать скриншот экрана",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "refresh_apps",
            "description": "Обновить список установленных приложений, если приложение не находится",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_notes",
            "description": "Найти в личных заметках ответ на вопрос пользователя",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Что найти, например: что я писал про дачу"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_note",
            "description": "Открыть заметку по названию",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Название или имя файла заметки"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recent_notes",
            "description": "Показать последние заметки",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_note",
            "description": "Добавить новую заметку от имени пользователя",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Короткое название заметки"},
                    "text": {"type": "string", "description": "Текст заметки"},
                },
                "required": ["title", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "refresh_notes",
            "description": "Переиндексировать папку заметок",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_clipboard",
            "description": "Прочитать вслух содержимое буфера обмена",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_clipboard",
            "description": "Положить текст в буфер обмена",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "Текст для буфера"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_info",
            "description": "Сообщить время, дату или состояние компьютера",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["time", "date", "memory", "cpu", "all"],
                        "description": "Что сообщить: время, дата, память, загрузка процессора или всё сразу",
                    }
                },
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Ввести текст в активное окно, как будто его напечатали",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "Текст для ввода"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Открыть поиск в интернете в фоновой вкладке браузера, не перехватывая фокус",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Что найти"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": "Создать напоминание или таймер на указанное время",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "О чём напомнить"},
                    "when": {
                        "type": "string",
                        "description": "Когда напомнить: через 10 минут, в 18:30, завтра в 9:00",
                    },
                },
                "required": ["text", "when"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "Показать активные напоминания",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_reminder",
            "description": "Отменить напоминание по названию",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Напоминание, которое отменить"}},
                "required": ["query"],
            },
        },
    },
]


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _normalize(value: str) -> str:
    value = value.lower().strip()
    return re.sub(r"[\s\-_.,:!?()]+", " ", value)


def _app_index() -> list[dict]:
    path = ROOT / _cfg().get("app_index", "app_index.json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


def resolve_app(name: str) -> dict | None:
    """Найти приложение в индексе по русскому названию или опечатке."""
    cfg = _cfg()
    aliases = cfg.get("aliases", {})
    raw = _normalize(name)

    if any(word in raw for word in ("настройки", "параметры", "settings")):
        return {"name": "Настройки", "target": "ms-settings:", "args": ""}
    if "панель управления" in raw:
        return {"name": "Панель управления", "target": "control.exe", "args": ""}

    index = _app_index()
    if not index:
        return None
    names = [entry["name"] for entry in index]

    # Если пользователь задал явный синоним — ищем только его, без «похожих».
    if raw in aliases:
        target_name = _normalize(aliases[raw])
        for entry in index:
            if target_name == _normalize(entry["name"]) or target_name in _normalize(entry["name"]):
                return entry
        return None

    key = raw
    exact = process.extractOne(key, names, scorer=fuzz.WRatio, score_cutoff=75)
    if not exact:
        return None
    return next(entry for entry in index if entry["name"] == exact[0])


def _send_app_command(code: int) -> None:
    user32 = ctypes.windll.user32
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW(HWND_BROADCAST, WM_APPCOMMAND, 0, code << 16)


def _window_titles() -> dict[int, list[str]]:
    import win32gui
    import win32process

    titles: dict[int, list[str]] = {}

    def callback(hwnd, _unused):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        titles.setdefault(pid, []).append(title.lower())

    win32gui.EnumWindows(callback, None)
    return titles


def _protected() -> set[str]:
    default = {
        "csrss.exe", "winlogon.exe", "svchost.exe", "services.exe", "lsass.exe",
        "smss.exe", "wininit.exe", "system", "registry", "python.exe", "pythonw.exe",
    }
    return {name.lower() for name in _cfg().get("protected_processes", default)}


def _matches(query: str, candidate: str, cutoff: int = 65) -> bool:
    a, b = _normalize(query), _normalize(candidate)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return fuzz.WRatio(a, b) >= cutoff


def _set_session_volume(app: str, direction: str) -> str:
    from comtypes import CoInitialize

    from pycaw.pycaw import AudioUtilities

    try:
        CoInitialize()
    except Exception:
        pass
    sessions = AudioUtilities.GetAllSessions()
    changed = 0
    for session in sessions:
        try:
            executable = getattr(session, "ExecutablePath", "") or ""
            process_name = Path(executable).name if executable else ""
            if not process_name:
                session_process = getattr(session, "Process", None)
                if session_process is not None:
                    process_name = session_process.name()
            if not _matches(app, process_name, 70):
                continue
            volume = session.SimpleAudioVolume
            if volume is None:
                continue
            if direction == "mute":
                volume.SetMute(1, None)
            elif direction == "unmute":
                volume.SetMute(0, None)
            else:
                getter = getattr(volume, "GetMasterVolume", None) or getattr(volume, "GetVolume", None)
                setter = getattr(volume, "SetMasterVolume", None) or getattr(volume, "SetVolume", None)
                if getter is None or setter is None:
                    continue
                current = getter()
                step = 0.1
                new = min(1.0, max(0.0, current + step if direction == "up" else current - step))
                setter(new, None)
            changed += 1
        except Exception:
            continue
    return f"Громкость изменена для приложений: {changed}" if changed else "Приложение с звуком не найдено"


def _open_file(query: str) -> str:
    cfg = _cfg()
    folders = [Path(p) for p in cfg.get("search_folders", [])]
    if not folders:
        folders = [
            Path.home() / "Documents",
            Path.home() / "Downloads",
            Path.home() / "Desktop",
            Path.home() / "Pictures",
        ]
    raw = query.strip().strip('"')
    candidate = Path(os.path.expandvars(raw))
    if candidate.exists():
        os.startfile(str(candidate))
        return f"Открыл: {candidate}"

    key = _normalize(raw)
    path_aliases = _cfg().get("path_aliases", {})
    key = _normalize(path_aliases.get(key, key))
    best = None
    for folder in folders:
        if not folder.exists():
            continue
        if _matches(key, folder.name, 70):
            best = folder
            break
        for child in folder.iterdir():
            if _matches(key, child.name, 70):
                best = child
                break
        if best:
            break
    if not best:
        return f"Не нашёл файл или папку: {raw}"
    os.startfile(str(best))
    return f"Открыл: {best}"


def _cdp_pages() -> list[dict]:
    port = int(_cfg().get("chrome_debug_port", 9222))
    try:
        import requests

        response = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=2)
        response.raise_for_status()
        return [
            page
            for page in response.json()
            if page.get("type") == "page" and page.get("webSocketDebuggerUrl")
        ]
    except Exception:
        return []


def _cdp_command(websocket_url: str, method: str, params: dict):
    import json as json_module
    import websocket

    ws = websocket.create_connection(websocket_url, timeout=5, suppress_origin=True)
    try:
        ws.send(
            json_module.dumps({"id": 1, "method": method, "params": params})
        )
        while True:
            message = json_module.loads(ws.recv())
            if message.get("id") == 1:
                return message.get("result", {})
    finally:
        ws.close()


def _browser_media(action: str) -> str | None:
    """Управляет видео в YouTube через DevTools без перехвата фокуса."""
    for page in _cdp_pages():
        url = page.get("url", "")
        if "youtube.com" not in url:
            continue
        target = page["webSocketDebuggerUrl"]
        if action == "play_pause":
            expression = (
                "(()=>{const v=document.querySelector('video'); if(!v) return 'no-video'; "
                "if(v.paused){v.play();return 'playing'} v.pause();return 'paused'})()"
            )
            result = _cdp_command(
                target, "Runtime.evaluate", {"expression": expression, "returnByValue": True}
            )
            value = (result.get("result") or {}).get("value")
            if value in ("playing", "paused"):
                return f"YouTube: {value}"
            continue
        keys = {"next": ("n", 78), "previous": ("p", 80)}
        if action in keys:
            key, code = keys[action]
            _cdp_command(
                target,
                "Input.dispatchKeyEvent",
                {"type": "keyDown", "key": key, "code": f"Key{key.upper()}", "windowsVirtualKeyCode": code},
            )
            _cdp_command(
                target,
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": key, "code": f"Key{key.upper()}", "windowsVirtualKeyCode": code},
            )
            return f"YouTube: {action}"
    return None


def _media_key_focus(action: str) -> str:
    """Запасной вариант: медиа-клавиша с временным фокусом на браузере."""
    import win32gui

    codes = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
    if action not in codes:
        return "Ошибка: неизвестное действие с медиа."
    previous = win32gui.GetForegroundWindow()
    titles = _window_titles()
    hwnd_target = None
    for pid, names in titles.items():
        if any("youtube" in name.lower() or "chrome" in name.lower() for name in names):
            candidates = _windows_for_pid(pid)
            if candidates:
                hwnd_target = candidates[0]
                break
    if hwnd_target is None:
        _send_app_command(codes[action])
        return "Медиа-команда отправлена"
    try:
        _bring_to_front(hwnd_target)
        time.sleep(0.2)
        user32 = ctypes.windll.user32
        user32.keybd_event(codes[action], 0, 0, 0)
        user32.keybd_event(codes[action], 0, 2, 0)
        time.sleep(0.2)
    finally:
        if previous and win32gui.IsWindow(previous):
            try:
                win32gui.SetForegroundWindow(previous)
            except Exception:
                pass
    return "Медиа-команда отправлена"


def _bring_to_front(hwnd: int) -> bool:
    import win32con
    import win32gui
    import win32process

    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        return True
    except Exception:
        pass
    try:
        current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
        ctypes.windll.user32.AttachThreadInput(current_thread, target_thread, True)
        ctypes.windll.user32.BringWindowToTop(hwnd)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        ctypes.windll.user32.AttachThreadInput(current_thread, target_thread, False)
        return True
    except Exception:
        return False


def _windows_for_pid(pid: int) -> list[int]:
    import win32gui
    import win32process

    found: list[int] = []

    def callback(hwnd, _unused):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
                found.append(hwnd)

    win32gui.EnumWindows(callback, None)
    return found


def _restore_app_window(query: str) -> str | None:
    """Если приложение уже запущено — развернуть его окно вместо нового запуска."""
    import win32con
    import win32gui

    titles = _window_titles()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = proc.info["name"] or ""
            names = titles.get(proc.info["pid"], [])
            if not (_matches(query, name) or any(_matches(query, item) for item in names)):
                continue
            for hwnd in _windows_for_pid(proc.info["pid"]):
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                else:
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                _bring_to_front(hwnd)
                return f"Развернул: {name or query}"
        except Exception:
            continue
    return None


def _minimize_app(query: str) -> str | None:
    import win32con
    import win32gui

    titles = _window_titles()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = proc.info["name"] or ""
            names = titles.get(proc.info["pid"], [])
            if not (_matches(query, name) or any(_matches(query, item) for item in names)):
                continue
            for hwnd in _windows_for_pid(proc.info["pid"]):
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                return f"Свернул: {name or query}"
        except Exception:
            continue
    return None


MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _read_clipboard() -> str:
    import pyperclip

    text = pyperclip.paste().strip()
    return text or "Буфер пуст"


def _paste_text(text: str) -> str:
    import pyperclip

    pyperclip.copy(text)
    vk_control, vk_v, keyup = 0x11, 0x56, 0x0002
    user32 = ctypes.windll.user32
    user32.keybd_event(vk_control, 0, 0, 0)
    user32.keybd_event(vk_v, 0, 0, 0)
    user32.keybd_event(vk_v, 0, keyup, 0)
    user32.keybd_event(vk_control, 0, keyup, 0)
    return f"Ввёл текст: {text}"


def _system_info(kind: str) -> str:
    now = datetime.now()
    if kind == "time":
        return f"Сейчас {now:%H:%M}"
    if kind == "date":
        return f"Сегодня {now.day} {MONTHS[now.month - 1]} {now.year} года"
    memory = psutil.virtual_memory()
    if kind == "memory":
        return f"Свободно {memory.available // (1024 ** 3)} гигабайт из {memory.total // (1024 ** 3)}"
    if kind == "cpu":
        return f"Загрузка процессора {int(psutil.cpu_percent(interval=0.4))} процентов"
    return (
        f"{now:%H:%M}, {now.day} {MONTHS[now.month - 1]} {now.year}. "
        f"Процессор {int(psutil.cpu_percent(interval=0.4))} процентов, "
        f"памяти свободно {memory.available // (1024 ** 3)} гигабайт."
    )


def _open_url_background(url: str) -> bool:
    cfg = _cfg()
    port = int(cfg.get("chrome_debug_port", 9222))
    try:
        import requests

        requests.get(f"http://127.0.0.1:{port}/json/version", timeout=1).raise_for_status()
        requests.put(f"http://127.0.0.1:{port}/json/new?{quote(url, safe='')}", timeout=5)
        return True
    except Exception:
        pass

    import win32con
    import win32gui
    import win32process

    browser = cfg.get("browser_path", "")
    if not browser or not Path(browser).exists():
        return False
    previous = win32gui.GetForegroundWindow()
    try:
        proc = subprocess.Popen([browser, "--new-window", url], shell=False)
    except Exception:
        return False
    time.sleep(2)
    windows: list[int] = []

    def callback(hwnd, _unused):
        if win32gui.IsWindowVisible(hwnd):
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if pid == proc.pid:
                windows.append(hwnd)

    win32gui.EnumWindows(callback, None)
    for hwnd in windows:
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
            win32gui.SetWindowPos(
                hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        except Exception:
            continue
    if previous and win32gui.IsWindow(previous):
        try:
            win32gui.SetForegroundWindow(previous)
        except Exception:
            pass
    return True


def execute_tool(name: str, arguments: dict[str, Any], cfg: dict | None = None, dry_run: bool = False) -> str:
    cfg = cfg or _cfg()
    label = f"{name}({json.dumps(arguments, ensure_ascii=False)})"
    if dry_run:
        return f"Без выполнения (dry-run): {label}"

    try:
        if name == "open_app":
            app = str(arguments.get("app", ""))
            restored = _restore_app_window(app)
            if restored:
                return restored
            resolved = resolve_app(app)
            if not resolved:
                return f"Не нашёл приложение «{app}». Скажите «Марк, обнови список приложений»."
            target, args = resolved["target"], resolved.get("args", "")
            if target.lower().startswith("ms-") or target.lower().endswith((".lnk", ".url")):
                os.startfile(target)
            elif target.lower().endswith(".exe"):
                parts = [target] + shlex.split(args)
                subprocess.Popen(parts, shell=False, cwd=str(ROOT))
            else:
                os.startfile(target)
            return f"Открыл: {resolved['name']}"

        if name == "minimize_app":
            result = _minimize_app(str(arguments.get("app", "")))
            return result or "Не нашёл открытое приложение, чтобы свернуть"

        if name == "close_app":
            app = str(arguments.get("app", ""))
            resolved = resolve_app(app)
            wanted = Path(resolved["target"]).stem if resolved else app
            titles = _window_titles()
            closed = []
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    pname = proc.info["name"] or ""
                    if pname.lower() in _protected():
                        continue
                    window_titles = titles.get(proc.info["pid"], [])
                    if _matches(wanted, pname) or any(_matches(wanted, t) for t in window_titles):
                        proc.terminate()
                        closed.append(pname)
                except Exception:
                    continue
            return f"Закрыл: {', '.join(closed)}" if closed else f"Не нашёл открытое приложение «{app}»"

        if name == "set_volume":
            direction = str(arguments.get("direction", ""))
            if direction not in ("up", "down", "mute", "unmute"):
                return "Ошибка: неизвестное направление громкости."
            _send_app_command(
                {"up": APPCOMMAND_VOLUME_UP, "down": APPCOMMAND_VOLUME_DOWN,
                 "mute": APPCOMMAND_VOLUME_MUTE, "unmute": APPCOMMAND_VOLUME_MUTE}[direction]
            )
            return {"up": "Сделал громче", "down": "Сделал тише", "mute": "Выключил звук", "unmute": "Включил звук"}[direction]

        if name == "media_control":
            action = str(arguments.get("action", ""))
            codes = {
                "play_pause": APPCOMMAND_MEDIA_PLAY_PAUSE,
                "next": APPCOMMAND_MEDIA_NEXTTRACK,
                "previous": APPCOMMAND_MEDIA_PREVIOUSTRACK,
                "stop": APPCOMMAND_MEDIA_STOP,
            }
            if action not in codes:
                return "Ошибка: неизвестное действие с медиа."
            browser_result = _browser_media(action)
            if browser_result:
                return browser_result
            return _media_key_focus(action)

        if name == "set_app_volume":
            return _set_session_volume(
                str(arguments.get("app", "")), str(arguments.get("direction", "down"))
            )

        if name == "open_path":
            return _open_file(str(arguments.get("path", "")))

        if name in ("add_reminder", "list_reminders", "cancel_reminder"):
            import reminders as reminders_module

            if name == "add_reminder":
                return reminders_module.add_reminder(
                    str(arguments.get("text", "")), str(arguments.get("when", ""))
                )
            if name == "list_reminders":
                return reminders_module.list_reminders()
            return reminders_module.cancel_reminder(str(arguments.get("query", "")))

        if name == "read_clipboard":
            return _read_clipboard()

        if name == "write_clipboard":
            import pyperclip

            text = str(arguments.get("text", ""))
            pyperclip.copy(text)
            return f"Скопировано в буфер: {text}"

        if name == "type_text":
            return _paste_text(str(arguments.get("text", "")))

        if name == "system_info":
            return _system_info(str(arguments.get("kind", "all")))

        if name == "search_web":
            query = str(arguments.get("query", "")).strip()
            if not query:
                return "Ошибка: пустой запрос."
            engine = _cfg().get("search_engine", "google")
            template = (
                "https://www.google.com/search?q={}"
                if engine == "google"
                else "https://yandex.ru/search/?text={}"
            )
            url = template.format(quote(query, safe=""))
            return "Поиск открыт в фоновой вкладке" if _open_url_background(url) else "Не удалось открыть браузер"

        if name == "refresh_apps":
            import build_app_index

            build_app_index.main()
            return "Список приложений обновлён"

        if name in ("search_notes", "get_note", "recent_notes", "add_note", "refresh_notes"):
            import notes as notes_module

            if not cfg.get("memory_enabled", True):
                return "Память отключена в настройках."
            if name == "search_notes":
                return notes_module.search_notes(str(arguments.get("query", "")))
            if name == "get_note":
                return notes_module.get_note(str(arguments.get("name", "")))
            if name == "recent_notes":
                return notes_module.recent_notes(int(arguments.get("limit", 5) or 5))
            if name == "add_note":
                return notes_module.add_note(
                    str(arguments.get("title", "Заметка")), str(arguments.get("text", ""))
                )
            return notes_module.build_index()

        if name == "lock_screen":
            ctypes.windll.user32.LockWorkStation()
            return "Экран заблокирован"

        if name == "screenshot":
            folder = Path(cfg.get("screenshot_dir", str(Path.home() / "Pictures" / "Mark")))
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"screen_{datetime.now():%Y%m%d_%H%M%S}.png"
            ImageGrab.grab().save(str(path))
            return f"Скриншот сохранён: {path}"

        return f"Ошибка: неизвестное действие {name}"
    except Exception as exc:
        return f"Ошибка при выполнении: {exc}"


def parse_intent(text: str, cfg: dict | None = None) -> tuple[str, dict[str, Any]] | None:
    """Запасной разбор, если модель не вызвала инструмент."""
    cfg = cfg or _cfg()
    low = _normalize(text)

    if any(w in low for w in ("пауза", "поставь на паузу", "приостанови")):
        return "media_control", {"action": "play_pause"}
    if "продолжи" in low or "возобнови" in low:
        return "media_control", {"action": "play_pause"}
    if any(w in low for w in ("следующая", "следующий трек", "дальше")):
        return "media_control", {"action": "next"}
    if any(w in low for w in ("предыдущая", "предыдущий трек", "назад")):
        return "media_control", {"action": "previous"}
    if "напомни" in low:
        rest = low.split("напомни", 1)[1].strip()
        return "add_reminder", {"text": rest, "when": rest}
    if "какие напоминания" in low or "список напоминаний" in low:
        return "list_reminders", {}
    if "отмени напоминание" in low:
        return "cancel_reminder", {"query": low.split("отмени напоминание", 1)[1].strip()}
    if "прочитай буфер" in low or "что в буфере" in low:
        return "read_clipboard", {}
    if "скопируй в буфер" in low:
        return "write_clipboard", {"text": low.split("скопируй в буфер", 1)[1].strip()}
    if "напечатай" in low or "введи текст" in low:
        query = low.split("напечатай", 1)[-1].split("введи текст", 1)[-1].strip()
        return "type_text", {"text": query}
    if "сколько времени" in low:
        return "system_info", {"kind": "time"}
    if "какая дата" in low or "какое число" in low:
        return "system_info", {"kind": "date"}
    if "найди в интернете" in low or "найди в google" in low:
        query = low.split("найди в интернете", 1)[-1].split("найди в google", 1)[-1].strip()
        return "search_web", {"query": query}
    if "обнови список приложений" in low or "обнови приложения" in low:
        return "refresh_apps", {}
    if any(w in low for w in ("скриншот", "снимок экрана")):
        return "screenshot", {}
    if "заблокируй экран" in low:
        return "lock_screen", {}
    if any(w in low for w in ("тише", "уменьши звук", "убавь звук")):
        return "set_volume", {"direction": "down"}
    if any(w in low for w in ("громче", "увеличь звук", "прибавь звук")):
        return "set_volume", {"direction": "up"}
    if "выключи звук" in low:
        return "set_volume", {"direction": "mute"}
    if "включи звук" in low:
        return "set_volume", {"direction": "unmute"}
    if "открой папку" in low or "открой файл" in low:
        query = low.split("открой", 1)[1].strip()
        query = re.sub(r"^(папку|файл)\s+", "", query)
        return "open_path", {"path": query}
    for verb in ("открой", "запусти", "закрой", "сверни"):
        if verb in low:
            rest = low.split(verb, 1)[1].strip()
            if verb == "сверни":
                return "minimize_app", {"app": rest}
            name = "close_app" if verb == "закрой" else "open_app"
            return name, {"app": rest}
    return None
