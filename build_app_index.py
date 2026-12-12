"""Собрать локальный индекс установленных приложений в app_index.json."""

import json
import os
import re
import winreg
from pathlib import Path

import win32com.client

ROOT = Path(__file__).resolve().parent
SKIP = re.compile(r"удал|uninstall|help|readme|support|документац|инструкц|installer|setup", re.I)


def main() -> None:
    shell = win32com.client.Dispatch("WScript.Shell")
    entries: dict[str, dict] = {}

    folders = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
        Path(os.environ.get("USERPROFILE", "")) / "Desktop",
        Path("C:/Users/Public/Desktop"),
    ]
    for folder in folders:
        if not folder.exists():
            continue
        for shortcut in folder.rglob("*.lnk"):
            name = shortcut.stem
            if SKIP.search(name):
                continue
            try:
                link = shell.CreateShortcut(str(shortcut))
                target = (link.TargetPath or "").strip()
                arguments = (link.Arguments or "").strip()
            except Exception:
                continue
            if not target:
                continue
            entries[name.lower()] = {"name": name, "target": target, "args": arguments}

    # Раздел реестра App Paths — то, что видно через «Выполнить».
    for hive, subkey in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
    ):
        try:
            key = winreg.OpenKey(hive, subkey)
        except OSError:
            continue
        count = winreg.QueryInfoKey(key)[0]
        for index in range(count):
            try:
                name = winreg.EnumKey(key, index)
                with winreg.OpenKey(key, name) as item:
                    target, _ = winreg.QueryValueEx(item, "")
                if target and not SKIP.search(name):
                    entries.setdefault(
                        name.lower().replace(".exe", ""),
                        {"name": name.replace(".exe", ""), "target": target.strip('"'), "args": ""},
                    )
            except Exception:
                continue

    special = {
        "настройки": {"name": "Настройки", "target": "ms-settings:", "args": ""},
        "параметры": {"name": "Параметры", "target": "ms-settings:", "args": ""},
        "settings": {"name": "Settings", "target": "ms-settings:", "args": ""},
        "панель управления": {"name": "Панель управления", "target": "control.exe", "args": ""},
        "диспетчер задач": {"name": "Диспетчер задач", "target": "taskmgr.exe", "args": ""},
        "проводник": {"name": "Проводник", "target": "explorer.exe", "args": ""},
        "блокнот": {"name": "Блокнот", "target": "notepad.exe", "args": ""},
        "калькулятор": {"name": "Калькулятор", "target": "calc.exe", "args": ""},
    }
    for key, value in special.items():
        entries.setdefault(key, value)

    data = [entries[key] for key in sorted(entries)]
    out = ROOT / "app_index.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Сохранено приложений: {len(data)} -> {out}")


if __name__ == "__main__":
    main()
