"""Desktop skills, callable explicitly or through a conservative command parser."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import psutil
from PIL import ImageGrab

from mark.desktop.apps import config as _cfg
from mark.desktop.apps import key, process_keys, resolve_app, window_action
from mark.data.reminders import DURATION, WHEN

from mark.paths import ROOT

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


@contextmanager
def _audio_context():
    import comtypes

    comtypes.CoInitialize()
    try:
        from pycaw.pycaw import AudioUtilities

        yield AudioUtilities
    finally:
        comtypes.CoUninitialize()


def _set_volume(direction: str) -> str:
    """Set mute explicitly: repeating "выключи звук" must never unmute."""
    with _audio_context() as audio:
        speakers = audio.GetSpeakers()
        if hasattr(speakers, "EndpointVolume"):
            endpoint = speakers.EndpointVolume
        else:  # Older supported pycaw versions.
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume

            endpoint = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            endpoint = endpoint.QueryInterface(IAudioEndpointVolume)
        if direction in ("mute", "unmute"):
            endpoint.SetMute(int(direction == "mute"), None)
        elif direction == "up":
            endpoint.VolumeStepUp(None)
        else:
            endpoint.VolumeStepDown(None)
    return {
        "up": "Сделал громче", "down": "Сделал тише",
        "mute": "Выключил звук", "unmute": "Включил звук",
    }[direction]


def _set_session_volume(app: str, direction: str, cfg: dict) -> str:
    names = process_keys(app, resolve_app(app, cfg, fuzzy=False))
    changed = 0
    with _audio_context() as audio:
        for session in audio.GetAllSessions():
            try:
                process = session.Process
                if process is None or key(process.name()).removesuffix(".exe") not in names:
                    continue
                volume = session.SimpleAudioVolume
                if direction in ("mute", "unmute"):
                    volume.SetMute(int(direction == "mute"), None)
                else:
                    value = volume.GetMasterVolume() + (0.1 if direction == "up" else -0.1)
                    volume.SetMasterVolume(min(1.0, max(0.0, value)), None)
                changed += 1
            except (OSError, psutil.Error):
                continue  # App closed while iterating sessions.
    return f"Изменил громкость: {app}" if changed else "Приложение со звуком не найдено"


# Opening a document by voice must not launch scripts, installers or shortcuts.
_DOCUMENTS = {
    ".pdf", ".docx", ".txt", ".rtf", ".md", ".odt", ".xlsx", ".csv", ".ods",
    ".pptx", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp3", ".wav", ".mp4",
}


def _open_file(query: str, cfg: dict) -> str:
    folders = cfg.get("search_folders") or [
        Path.home() / folder for folder in ("Documents", "Downloads", "Desktop", "Pictures")
    ]
    raw = query.strip().strip('"')
    if not raw:
        return "Уточните имя файла или папки."
    aliases = {"документы": "Documents", "загрузки": "Downloads", "рабочий стол": "Desktop",
               "изображения": "Pictures", **cfg.get("path_aliases", {})}
    requested = Path(os.path.expandvars(aliases.get(key(raw), raw))).expanduser()
    if ".." in requested.parts or str(requested).startswith(("//", "\\\\")):
        return "Укажите локальный файл в папке поиска."
    matches = set()
    for folder in folders:
        try:
            root = Path(os.path.expandvars(str(folder))).expanduser().resolve(strict=True)
            if requested.is_absolute() and not requested.is_relative_to(root):
                continue
            candidate = root / requested
            if candidate.exists():
                possible = [candidate]
            elif requested.parent != Path("."):
                continue
            elif key(requested.name) == key(root.name):
                possible = [root]
            else:
                possible = [item for item in root.iterdir()
                            if key(requested.name) in (key(item.name), key(item.stem))]
            for path in possible:
                actual = path.resolve(strict=True)
                if not actual.is_relative_to(root):
                    continue
                if actual.is_dir() or (actual.is_file() and actual.suffix.lower() in _DOCUMENTS):
                    matches.add(actual)
        except (OSError, RuntimeError, ValueError):
            continue
    if not matches:
        return f"Не нашёл файл или папку в разрешённых каталогах: {raw}"
    if len(matches) > 1:
        return "Нашёл несколько вариантов. Уточните полный путь."
    target = matches.pop()
    os.startfile(str(target))
    return f"Открыл: {target}"


def _cdp_pages(port: int) -> list[dict]:
    try:
        import requests

        response = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=1, allow_redirects=False)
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
        for _ in range(32):
            message = json_module.loads(ws.recv())
            if message.get("id") == 1:
                if "error" in message:
                    raise RuntimeError("Браузер отклонил команду")
                return message.get("result", {})
        raise RuntimeError("Не удалось подтвердить команду браузера")
    finally:
        ws.close()


def _browser_media(action: str, cfg: dict) -> str | None:
    """Управляет видео в YouTube через DevTools без перехвата фокуса."""
    if action == "stop":
        return None
    port = int(cfg.get("chrome_debug_port", 9222))
    for page in _cdp_pages(port):
        host = urlsplit(page.get("url", "")).hostname or ""
        if host != "youtube.com" and not host.endswith(".youtube.com"):
            continue
        target = page["webSocketDebuggerUrl"]
        ws = urlsplit(target)
        if ws.scheme != "ws" or ws.hostname not in ("127.0.0.1", "localhost", "::1") or ws.port != port:
            continue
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
                {"type": "keyDown", "key": key, "code": f"Key{key.upper()}", "windowsVirtualKeyCode": code, "modifiers": 8},
            )
            _cdp_command(
                target,
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": key, "code": f"Key{key.upper()}", "windowsVirtualKeyCode": code, "modifiers": 8},
            )
            return f"YouTube: {action}"
    return None


def _media_key(action: str) -> str:
    """Send an actual media key, not its virtual-key code as a WM_APPCOMMAND."""
    code = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}[action]
    user32 = ctypes.windll.user32
    user32.keybd_event(code, 0, 0, 0)
    user32.keybd_event(code, 0, 2, 0)
    return "Медиа-команда отправлена"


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
    return "Текст вставлен"


def _system_info(kind: str) -> str:
    now = datetime.now()
    if kind == "time":
        return f"Сейчас {now:%H:%M}"
    if kind == "date":
        return f"Сегодня {now.day} {MONTHS[now.month - 1]} {now.year} года"
    if kind == "cpu":
        return f"Загрузка процессора {int(psutil.cpu_percent(interval=0.1))} процентов"
    memory = psutil.virtual_memory()
    if kind == "memory":
        return f"Свободно {memory.available // (1024 ** 3)} гигабайт из {memory.total // (1024 ** 3)}"
    return (
        f"{now:%H:%M}, {now.day} {MONTHS[now.month - 1]} {now.year}. "
        f"Процессор {int(psutil.cpu_percent(interval=0.1))} процентов, "
        f"памяти свободно {memory.available // (1024 ** 3)} гигабайт."
    )


def _open_url_background(url: str, cfg: dict) -> str:
    import requests

    port = int(cfg.get("chrome_debug_port", 9222))
    try:
        endpoint = f"http://127.0.0.1:{port}/json/new?{quote(url, safe='')}"
        response = requests.put(endpoint, timeout=1, allow_redirects=False)
        if 200 <= response.status_code < 300:
            return "Открыл поиск в браузере"
        return "Браузер отклонил запрос на открытие вкладки."
    except requests.ConnectionError:
        pass
    except requests.RequestException:
        return "Не удалось подтвердить открытие вкладки."

    browser = cfg.get("browser_path")
    if not browser or not Path(browser).is_file():
        return "Не удалось открыть браузер"
    # Ask Windows not to activate the window. An existing browser may ignore this.
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4  # SW_SHOWNOACTIVATE
    subprocess.Popen([browser, "--new-window", url], shell=False, startupinfo=info)
    return "Отправил запрос на открытие поиска"


def execute_tool(name: str, arguments: dict[str, Any], cfg: dict | None = None, dry_run: bool = False) -> str:
    if dry_run:
        return f"Без выполнения (dry-run): {name}({json.dumps(arguments, ensure_ascii=False)})"
    if cfg is None:
        cfg = _cfg()

    try:
        if name in {"open_app", "minimize_app", "close_app"}:
            app = str(arguments.get("app", "")).strip()
            if not app:
                return "Уточните название приложения."
            resolved = resolve_app(app, cfg, fuzzy=name == "open_app")
            result = window_action(name, app, cfg, resolved)
            if result:
                return result
            if name != "open_app":
                return f"Не нашёл открытое окно «{app}». Уточните название."
            if not resolved:
                return f"Не нашёл приложение «{app}». Скажите «Марк, обнови список приложений»."
            target, args = resolved["target"], resolved.get("args", "")
            if target.lower().endswith(".exe"):
                # Shortcut arguments use Windows quoting, not POSIX shlex.
                cmd = subprocess.list2cmdline([target]) + (" " + args if args else "")
                subprocess.Popen(cmd, executable=target, shell=False, cwd=str(ROOT))
            else:
                os.startfile(target)
            return f"Открыл: {resolved['name']}"

        if name in {"set_volume", "set_app_volume"}:
            direction = arguments.get("direction")
            if direction not in ("up", "down", "mute", "unmute"):
                return "Ошибка: неизвестное направление громкости."
            if name == "set_volume":
                return _set_volume(direction)
            return _set_session_volume(str(arguments.get("app", "")), direction, cfg)

        if name == "media_control":
            action = arguments.get("action")
            if action not in ("play_pause", "next", "previous", "stop"):
                return "Ошибка: неизвестное действие с медиа."
            return _browser_media(action, cfg) or _media_key(action)

        if name == "open_path":
            return _open_file(str(arguments.get("path", "")), cfg)

        if name in ("add_reminder", "list_reminders", "cancel_reminder"):
            from mark.data import reminders as reminders_module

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
            return "Текст скопирован в буфер"

        if name == "type_text":
            return _paste_text(str(arguments.get("text", "")))

        if name == "system_info":
            return _system_info(str(arguments.get("kind", "all")))

        if name == "search_web":
            query = str(arguments.get("query", "")).strip()
            if not query:
                return "Ошибка: пустой запрос."
            engine = cfg.get("search_engine", "google")
            template = (
                "https://www.google.com/search?q={}"
                if engine == "google"
                else "https://yandex.ru/search/?text={}"
            )
            url = template.format(quote(query, safe=""))
            return _open_url_background(url, cfg)

        if name == "refresh_apps":
            from tools.setup import build_app_index as build_app_index

            build_app_index.main()
            return "Список приложений обновлён"

        if name in ("search_notes", "get_note", "recent_notes", "add_note", "refresh_notes"):
            from mark.data import notes as notes_module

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
            if ctypes.windll.user32.LockWorkStation():
                return "Запросил блокировку экрана"
            return "Не удалось заблокировать экран"

        if name == "screenshot":
            folder = Path(cfg.get("screenshot_dir", str(Path.home() / "Pictures" / "Mark")))
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"screen_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
            ImageGrab.grab().save(str(path))
            return f"Скриншот сохранён: {path}"

        return f"Ошибка: неизвестное действие {name}"
    except Exception as exc:
        return f"Ошибка при выполнении: {exc}"


# Keep command words separate from payloads: never lowercase a URL, a filename
# or dictated text, and never treat "пауза" inside a reminder as a media command.
_SIMPLE = {
    "пауза": ("media_control", "action", "play_pause"),
    "поставь на паузу": ("media_control", "action", "play_pause"),
    "приостанови": ("media_control", "action", "play_pause"),
    "продолжи": ("media_control", "action", "play_pause"),
    "возобнови": ("media_control", "action", "play_pause"),
    "следующая песня": ("media_control", "action", "next"),
    "следующий трек": ("media_control", "action", "next"),
    "предыдущая песня": ("media_control", "action", "previous"),
    "предыдущий трек": ("media_control", "action", "previous"),
    "прочитай буфер": ("read_clipboard", None, None),
    "прочитай буфер обмена": ("read_clipboard", None, None),
    "что в буфере": ("read_clipboard", None, None),
    "сколько времени": ("system_info", "kind", "time"),
    "который час": ("system_info", "kind", "time"),
    "какая дата": ("system_info", "kind", "date"),
    "какое число": ("system_info", "kind", "date"),
    "сколько памяти свободно": ("system_info", "kind", "memory"),
    "загрузка процессора": ("system_info", "kind", "cpu"),
    "обнови список приложений": ("refresh_apps", None, None),
    "обнови приложения": ("refresh_apps", None, None),
    "скриншот": ("screenshot", None, None),
    "сделай скриншот": ("screenshot", None, None),
    "сделай снимок экрана": ("screenshot", None, None),
    "заблокируй экран": ("lock_screen", None, None),
    "какие напоминания": ("list_reminders", None, None),
    "список напоминаний": ("list_reminders", None, None),
    "покажи последние заметки": ("recent_notes", None, None),
    "обнови заметки": ("refresh_notes", None, None),
}
_PAYLOADS = (
    (r"скопируй в буфер(?: обмена)?", "write_clipboard", "text"),
    (r"напечатай|введи текст", "type_text", "text"),
    (r"найди в (?:интернете|google|гугле)", "search_web", "query"),
    (r"отмени напоминание(?: про)?", "cancel_reminder", "query"),
    (r"что я писал про|найди в заметках", "search_notes", "query"),
    (r"открой заметку|прочитай заметку", "get_note", "name"),
)
_DIRECTIONS = {
    "тише": "down", "уменьши звук": "down", "убавь звук": "down",
    "громче": "up", "увеличь звук": "up", "прибавь звук": "up",
    "выключи звук": "mute", "включи звук": "unmute",
}
_MORE_ACTIONS = re.compile(
    r"[,;.!?]|\b(?:и|затем|потом|после этого|не|или)\b", re.I
)


def parse_intent(text: str, cfg: dict | None = None) -> tuple[str, dict[str, Any]] | None:
    """Only self-contained, explicit commands. Ambiguity belongs to dialogue."""
    wake = (cfg or {}).get("wake_word", "Марк")
    raw = re.sub(r"^" + re.escape(wake) + r"\b[\s,:\-]*", "", text.strip(), flags=re.I)
    raw = re.sub(r"^пожалуйста[,\s]+", "", raw, flags=re.I)
    for pattern, action, field in _PAYLOADS:
        match = re.fullmatch(rf"(?:{pattern})(?:\s*[:,]\s*|\s+)(.+)", raw, re.I | re.S)
        if match:
            value = match[1].strip()
            return (action, {field: value}) if value else None
    note = re.fullmatch(r"(?:добавь в заметки|запиши в заметки|создай заметку)[:,\s]+(.+)", raw, re.I | re.S)
    if note and note[1].strip():
        return "add_note", {"title": "Заметка", "text": note[1].strip()}
    clean = raw.rstrip(".!?").strip()
    normalized = key(clean)
    if normalized in _SIMPLE:
        action, field, value = _SIMPLE[normalized]
        return action, {field: value} if field else {}
    if normalized.startswith("напомни"):
        for pattern in (
            rf"(?P<when>{WHEN})[,\s]+(?P<text>.+)",
            rf"(?P<text>.+?)[,\s]+(?P<when>{WHEN})",
        ):
            reminder = re.fullmatch(r"напомни(?: мне)?\s+" + pattern, clean, re.I)
            if reminder:
                return "add_reminder", {"when": reminder["when"], "text": reminder["text"].strip()}
        return None
    timer = re.fullmatch(rf"(?:поставь |запусти )?таймер на ({DURATION})", normalized)
    if timer:
        return "add_reminder", {"when": "через " + timer[1], "text": "Таймер истёк"}
    volume = re.fullmatch(
        r"(?:сделай )?(" + "|".join(_DIRECTIONS) + r")(?: (?:только |в )?(.+))?", normalized
    )
    if volume:
        direction = _DIRECTIONS[volume[1]]
        if not volume[2]:
            return "set_volume", {"direction": direction}
        if not _MORE_ACTIONS.search(volume[2]):
            return "set_app_volume", {"direction": direction, "app": volume[2]}
        return None
    match = re.fullmatch(r"(открой|запусти|закрой|сверни)\s+(.+)", clean, re.I)
    if match:
        verb, target = match[1].casefold(), match[2].strip()
        if verb == "открой":
            file_match = re.fullmatch(r"(?:папку|файл)\s+(.+)", target, re.I)
            if file_match:
                return "open_path", {"path": file_match[1].strip()}
            if key(target) in {"документы", "загрузки", "рабочий стол", "изображения"}:
                return "open_path", {"path": target}
        if _MORE_ACTIONS.search(target):
            return None
        action = {"сверни": "minimize_app", "закрой": "close_app"}.get(verb, "open_app")
        return action, {"app": target}
    return None
