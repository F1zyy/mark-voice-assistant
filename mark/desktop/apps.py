"""Portable app lookup; all Windows calls are deferred until an actual command."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PureWindowsPath

import psutil
from rapidfuzz import fuzz, process

from mark.paths import ROOT, local_file
BUILTINS = {
    "настройки": "ms-settings:",
    "параметры": "ms-settings:",
    "settings": "ms-settings:",
    "панель управления": "control.exe",
    "диспетчер задач": "taskmgr.exe",
    "проводник": "explorer.exe",
    "блокнот": "notepad.exe",
    "калькулятор": "calc.exe",
}
PROTECTED = {
    "csrss.exe", "winlogon.exe", "svchost.exe", "services.exe", "lsass.exe",
    "smss.exe", "wininit.exe", "system", "registry", "python.exe", "pythonw.exe",
    "dwm.exe", "sihost.exe", "fontdrvhost.exe", "logonui.exe",
}


def key(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


def _signature(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


@lru_cache(maxsize=1)
def _load_config(path: Path, signature: tuple) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data if isinstance(data, dict) else {}


def config() -> dict:
    path = ROOT / "config.json"
    try:
        return _load_config(path, _signature(path))
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=2)
def _load_apps(path: Path, signature: tuple) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        return {}
    apps = {}
    for entry in data:
        if not isinstance(entry, dict):
            continue
        name, target = entry.get("name"), entry.get("target")
        if not isinstance(name, str) or not name.strip() or not isinstance(target, str) or not target.strip():
            continue
        apps[key(name)] = entry
    return apps


def _apps(cfg: dict) -> dict[str, dict]:
    path = local_file(cfg.get("app_index", "app_index.json"), root=ROOT, create=False)
    try:
        return _load_apps(path, _signature(path))
    except (OSError, ValueError):
        return {}


def resolve_app(name: str, cfg: dict | None = None, *, fuzzy: bool = True) -> dict | None:
    """O(1) cached exact match; aliases are explicit and never autocorrected."""
    if cfg is None:
        cfg = config()
    query = key(name)
    if not query:
        return None
    aliases = cfg.get("aliases", {})
    alias = next((v for k, v in aliases.items() if key(k) == query), None)
    if alias is not None:
        query = key(alias)
        if not query:
            return None
    if query in BUILTINS:
        target = BUILTINS[query]
        if target.endswith(".exe"):
            # CreateProcess with an explicit application name does not search PATH.
            windows = PureWindowsPath(os.environ.get("SystemRoot", r"C:\Windows"))
            folder = windows if target == "explorer.exe" else windows / "System32"
            target = str(folder / target)
        return {"name": query.capitalize(), "target": target, "args": ""}
    apps = _apps(cfg)
    if query in apps:
        return apps[query].copy()
    if alias is not None:
        # «chrome» may refer to «Google Chrome», but must never pick the first of several.
        matches = [item for label, item in apps.items() if f" {query} " in f" {label} "]
        return matches[0].copy() if len(matches) == 1 else None
    if not fuzzy or len(query) < 3:
        return None
    matches = process.extract(query, apps.keys(), scorer=fuzz.ratio, score_cutoff=78, limit=2)
    if not matches or (len(matches) > 1 and matches[0][1] - matches[1][1] < 5):
        return None
    return apps[matches[0][0]].copy()


def process_keys(query: str, resolved: dict | None) -> set[str]:
    """Accept exact executable names only, not helpers such as a shared updater."""
    names = {key(query).removesuffix(".exe")}
    if resolved:
        target = PureWindowsPath(resolved["target"])
        names.add(key(resolved["name"]))
        if target.suffix.casefold() == ".exe" and not resolved.get("args"):
            names.add(key(target.stem))
        if resolved["target"] == "ms-settings:":
            names.add("systemsettings")
    return names - {""}


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    process: str
    title: str


def visible_windows() -> list[Window]:
    """Enumerate once; do not walk every background process or re-scan per PID."""
    import win32gui
    import win32process

    found = []
    processes = {}

    def visit(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if pid not in processes:
                processes[pid] = psutil.Process(pid).name()
            found.append(Window(hwnd, pid, processes[pid], title))
        except (OSError, psutil.Error, win32gui.error):
            return  # The window may have disappeared during enumeration.

    win32gui.EnumWindows(visit, None)
    return found


def window_action(action: str, query: str, cfg: dict, resolved: dict | None) -> str | None:
    """Never force-kill on a voice command. Let the app handle unsaved work."""
    import win32con
    import win32gui
    import win32process

    names = process_keys(query, resolved)
    if not names:
        return None
    windows = visible_windows()
    matches = [w for w in windows if key(w.process).removesuffix(".exe") in names]
    if not matches:
        matches = [w for w in windows if key(w.title) in names]
    if not matches:
        return None
    if action != "open_app" and len(matches) != 1:
        return "Нашёл несколько окон. Уточните полное название окна."
    win = matches[0]
    if win32process.GetWindowThreadProcessId(win.hwnd)[1] != win.pid:
        return "Окно изменилось. Повторите команду."
    if action == "close_app":
        protected = PROTECTED.union(key(name) for name in cfg.get("protected_processes", ()))
        if not win.process or key(win.process) in protected or win.pid == os.getpid():
            return "Не закрываю защищённое приложение."
        win32gui.PostMessage(win.hwnd, win32con.WM_CLOSE, 0, 0)
        return f"Запросил закрытие окна: {win.process}"
    if action == "minimize_app":
        win32gui.ShowWindow(win.hwnd, win32con.SW_MINIMIZE)
        return f"Свернул: {win.process}"
    if win32gui.IsIconic(win.hwnd):
        win32gui.ShowWindow(win.hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(win.hwnd)
    except win32gui.error:
        return f"{win.process} уже открыт, но Windows не переключила фокус."
    return f"Развернул: {win.process}"
