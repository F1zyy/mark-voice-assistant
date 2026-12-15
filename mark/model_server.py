"""One llama.cpp command for the desktop daemon and the Windows launcher."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from mark.paths import ROOT, local_file
EXE = ROOT / "llama" / "llama-server.exe"
MODEL = ROOT / "models" / "Qwen3-4B-Q4_K_M.gguf"


def command(cfg: dict) -> list[str]:
    low = cfg.get("low_memory", False)
    if not isinstance(low, bool):
        raise ValueError("low_memory: укажите true или false без кавычек")
    return [
        str(EXE), "-m", str(MODEL),
        "--host", "127.0.0.1", "--port", "1234",
        "--ctx-size", "4096" if low else "8192",
        "--parallel", "1" if low else "4",
        "--n-gpu-layers", "99",
    ]


def server_alive(cfg: dict) -> bool:
    import requests

    try:
        response = requests.get(cfg["lm_studio_url"].rstrip("/") + "/models", timeout=1)
        return response.status_code == 200
    except Exception:
        return False


def ensure_server(cfg: dict, *, log=None, stop_event: threading.Event | None = None) -> subprocess.Popen | None:
    """Поднимает llama.cpp, если сервер ещё не отвечает."""
    if server_alive(cfg):
        return None

    log = log or (lambda _message: None)
    stop_event = stop_event if stop_event is not None else threading.Event()
    if not EXE.is_file() or not MODEL.is_file():
        log("ОШИБКА: не найден llama-server.exe или модель Qwen3-4B")
        return None

    log("Запускаю локальный сервер модели...")
    with local_file("llama.log", root=ROOT).open("ab") as log_file:
        proc = subprocess.Popen(
            command(cfg),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            cwd=str(ROOT),
        )
    for _ in range(80):
        if server_alive(cfg):
            log("Сервер модели готов.")
            return proc
        if proc.poll() is not None:
            log("Процесс сервера завершился. Проверьте llama.log.")
            return None
        if stop_event.wait(0.5):
            return proc
    log("ОШИБКА: сервер модели не поднялся за 40 секунд. Смотрите llama.log")
    return proc


def main() -> int:
    try:
        path = ROOT / "config.json"
        cfg = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        if not isinstance(cfg, dict):
            raise ValueError("config.json должен содержать объект")
        args = command(cfg)
        for file in (EXE, MODEL):
            if not file.is_file():
                raise FileNotFoundError(f"Не найден файл: {file}")
        return subprocess.run(args, cwd=ROOT, check=False).returncode
    except (OSError, ValueError) as exc:
        print(f"Не удалось запустить модель: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
