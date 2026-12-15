"""Cooperative desktop stop; one daemon per project in the Windows session."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_EVENT = "Local\\MarkStop-" + hashlib.sha256(os.fsencode(os.path.normcase(ROOT))).hexdigest()
_handle = None  # Keep the instance guard alive through daemon shutdown.


def start_instance(stop: threading.Event) -> bool:
    if os.name != "nt":
        return True

    import win32api
    import win32event
    import winerror

    global _handle
    event = win32event.CreateEvent(None, True, False, _EVENT)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        event.Close()
        return False

    _handle = event

    def wait_for_stop():
        if win32event.WaitForSingleObject(event, win32event.INFINITE) == win32event.WAIT_OBJECT_0:
            stop.set()

    threading.Thread(target=wait_for_stop, name="mark-stop", daemon=True).start()
    return True


def request_stop() -> bool:
    """Never stop a different Python process, even if its command line looks similar."""
    if os.name != "nt":
        return False

    import pywintypes
    import win32event
    import winerror

    try:
        event = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, _EVENT)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_FILE_NOT_FOUND:
            return False
        raise
    try:
        win32event.SetEvent(event)
        return True
    finally:
        event.Close()


if __name__ == "__main__":
    print("Остановка запрошена." if request_stop() else "Марк не запущен.")
