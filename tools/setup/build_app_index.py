"""Собрать локальный индекс установленных приложений в app_index.json."""

import json
import os
import re
import tempfile
from pathlib import Path


from mark.desktop.apps import BUILTINS, config

from mark.paths import ROOT, local_file
SKIP = re.compile(r"удал|uninstall|help|readme|support|документац|инструкц|installer|setup", re.I)


def main() -> None:
    import winreg
    import win32com.client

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
        with key:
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

    for name, target in BUILTINS.items():
        entries.setdefault(name, {"name": name.capitalize(), "target": target, "args": ""})

    data = [entries[key] for key in sorted(entries)]
    out = local_file(config().get("app_index", "app_index.json"), root=ROOT)
    out.parent.mkdir(parents=True, exist_ok=True)
    # A running daemon must never see a partially written index.
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(out)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Сохранено приложений: {len(data)} -> {out}")


if __name__ == "__main__":
    main()
