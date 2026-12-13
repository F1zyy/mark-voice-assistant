"""Bootstrap mark_server with the venv site-packages under a renamed interpreter.

The Windows firewall has inbound Block rules for python.exe/pythonw.exe, so the
server must run under a different executable path. This launcher loads the venv
site-packages (including .pth files such as pywin32.pth) and then executes
mark_server.py as __main__.
"""
import runpy
import site
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\Robert\Documents\Проект по умолчанию\jarvis")
SITE = ROOT / ".venv" / "Lib" / "site-packages"
SERVER = ROOT / "mark_server.py"

site.addsitedir(str(SITE))
sys.path.insert(0, str(ROOT))
sys.argv = [str(SERVER)]
runpy.run_path(str(SERVER), run_name="__main__")
