"""Compatibility entry point. Run with the normal project venv Python."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().with_name("mark_server.py")), run_name="__main__")
