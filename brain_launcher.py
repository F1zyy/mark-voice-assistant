"""One llama.cpp command for the desktop daemon and the Windows launcher."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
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
