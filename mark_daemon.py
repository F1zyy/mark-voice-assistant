r"""Марк — постоянно работающий голосовой помощник на ПК.

Запуск (без консоли):
    .venv\Scripts\pythonw.exe mark_daemon.py

Проверка слова-триггера на файле:
    .venv\Scripts\python.exe mark_daemon.py --test-wake models\test_voice.wav
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from voice_input import BLOCK, RATE, Listener, WakeStream, read_audio, wake_pattern
from skills import TOOLS, execute_tool, parse_intent
import request_log

ROOT = Path(__file__).resolve().parent
DRY_RUN = False

try:
    from jarvis_core import Brain, Config, Speaker, Transcriber
except ImportError:
    sys.path.insert(0, str(ROOT))
    from jarvis_core import Brain, Config, Speaker, Transcriber

LOG = logging.getLogger("mark")
listener = None
stop_event = threading.Event()
ANNOUNCE_LOCK = threading.Lock()


def setup_logging(cfg: Config) -> None:
    log_path = ROOT / cfg.get("log_file", "mark.log")
    LOG.setLevel(logging.INFO)
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(handler)
    if sys.stdout is not None:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%H:%M:%S"))
        LOG.addHandler(stream)


def say(message: str) -> None:
    LOG.info(message)


def server_alive(cfg: Config) -> bool:
    import requests

    try:
        response = requests.get(cfg["lm_studio_url"].rstrip("/") + "/models", timeout=1)
        return response.status_code == 200
    except Exception:
        return False


def ensure_server(cfg: Config) -> subprocess.Popen | None:
    """Поднимает llama.cpp, если сервер ещё не отвечает."""
    if server_alive(cfg):
        return None

    from brain_launcher import EXE, MODEL, command

    if not EXE.is_file() or not MODEL.is_file():
        say("ОШИБКА: не найден llama-server.exe или модель Qwen3-4B")
        return None

    say("Запускаю локальный сервер модели...")
    with open(ROOT / "llama.log", "ab") as log_file:
        proc = subprocess.Popen(
            command(cfg),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            cwd=str(ROOT),
        )
    for _ in range(80):
        if server_alive(cfg):
            say("Сервер модели готов.")
            return proc
        if proc.poll() is not None:
            say("Процесс сервера завершился. Проверьте llama.log.")
            return None
        if stop_event.wait(0.5):
            return proc
    say("ОШИБКА: сервер модели не поднялся за 40 секунд. Смотрите llama.log")
    return proc


def strip_wake(text: str, cfg: Config) -> str:
    word = cfg["wake_word"].lower()
    result = re.sub(r"^\s*" + re.escape(word) + r"\b[\s,:\-]*", "", text.strip(), flags=re.I)
    return result.strip()


def _run_action(cfg: Config, name: str, arguments: dict) -> dict:
    result = execute_tool(name, arguments, cfg, dry_run=DRY_RUN)
    say(f"Действие: {name}")
    return {"name": name, "args": arguments, "result": result}


def _read_action_allowed(name: str, text: str) -> bool:
    # LLM can interpret read-only queries, never synthesize mutations.
    required = {
        "search_notes": r"\b(?:заметк\w*|писал\w*)\b",
        "get_note": r"\bзаметк\w*\b",
        "recent_notes": r"\bзаметк\w*\b",
        "system_info": r"\b(?:время|дата|память|процессор|загрузка|часов)\b",
        "list_reminders": r"\bнапоминани\w*\b",
    }
    return name in required and bool(re.search(required[name], text, re.I))


def announce(speaker: Speaker, text: str) -> None:
    """Пока звучат напоминания, проба голоса или ответ, не слушать самого себя."""
    with ANNOUNCE_LOCK:
        mic = listener
        if mic is not None:
            mic.set_speaking(True)
        try:
            speaker.speak(text)
        except Exception as exc:
            say(f"Ошибка озвучки: {exc}")
        finally:
            if mic is not None:
                mic.set_speaking(False)


class ReminderScheduler:
    """Раз в секунду проверяет, не пора ли напомнить."""

    def __init__(self, speaker: Speaker):
        self.speaker = speaker
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        import reminders

        while not stop_event.is_set():
            try:
                for item in reminders.pop_due():
                    say(f"Напоминание: {item['text']}")
                    announce(self.speaker, f"Напоминание: {item['text']}")
            except Exception as exc:
                say(f"Ошибка напоминаний: {exc}")
            stop_event.wait(1)


class SpeechQueue:
    """Один ленивый работник на ответ; drain завершает его и ждёт звук."""

    def __init__(self, speaker: Speaker):
        self.speaker = speaker
        self.queue: queue.Queue[str | None] = queue.Queue(maxsize=8)
        self.worker: threading.Thread | None = None

    def _run(self) -> None:
        while (text := self.queue.get()) is not None:
            announce(self.speaker, text)

    def put(self, text: str) -> None:
        if self.worker is None:
            self.worker = threading.Thread(target=self._run, name="mark-speech", daemon=True)
            self.worker.start()
        self.queue.put(text)

    def drain(self) -> None:
        if self.worker is not None:
            self.queue.put(None)
            self.worker.join()
            self.worker = None


def handle_text(cfg: Config, brain: Brain | None, speaker: Speaker, text: str) -> None:
    text = strip_wake(text, cfg)
    if not text:
        say("Команда не распознана")
        return
    started = time.monotonic()
    skills_enabled = cfg.get("skills_enabled", True)
    intent = parse_intent(text, cfg) if skills_enabled else None
    actions = []
    route_label = "QWEN"
    spoken = False

    def executor(name: str, arguments: dict) -> str:
        if not _read_action_allowed(name, text):
            return "Отклонено: действие не подтверждено фразой"
        return _run_action(cfg, name, arguments)["result"]

    if intent:
        # The local parser determines both operation and arguments, not the model.
        name, arguments = intent
        action = _run_action(cfg, name, arguments)
        actions = [action]
        answer = action["result"]
        route_label = "FAST"
    else:
        tts = SpeechQueue(speaker) if not DRY_RUN and cfg.get("stream_answers", True) else None

        def on_sentence(sentence: str) -> None:
            nonlocal spoken
            if tts is None or not sentence.strip():
                return
            if not spoken:
                say(f"Тайминг: текст → первое предложение = {time.monotonic() - started:.2f} с")
            spoken = True
            tts.put(sentence.strip())

        try:
            if brain is None:
                raise RuntimeError("model not started")
            tools = [
                tool for tool in TOOLS
                if skills_enabled and _read_action_allowed(tool["function"]["name"], text)
            ]
            if tts is not None:
                answer, actions = brain.ask_stream_with_tools(text, tools, executor, on_sentence)
            else:
                answer, actions = brain.ask_with_tools(text, tools, executor)
        except RuntimeError as exc:
            say(f"Ошибка модели: {type(exc).__name__}")
            answer = "Не удалось получить ответ от модели, сэр."
            route_label = "ERROR"
        finally:
            if tts is not None:
                tts.drain()

    request_log.log_request(
        "pc", "WHISPER", text, route_label, actions[-1]["name"] if actions else "-",
        answer, time.monotonic() - started,
    )
    if DRY_RUN:
        say(answer)
    elif not spoken and answer:
        announce(speaker, answer)


def process_command(cfg: Config, transcriber: Transcriber, brain: Brain, speaker: Speaker) -> None:
    try:
        generation, audio = listener.queue.get(timeout=1)
    except queue.Empty:
        return
    try:
        if generation is not listener.generation or listener.paused or stop_event.is_set():
            return
        text = transcriber.transcribe(listener.prepare(audio))
        if generation is not listener.generation or listener.paused or stop_event.is_set():
            return  # нажали паузу в процессе распознавания
        if listener.wake_time:
            say(f"Тайминг: слово → текст = {time.monotonic() - listener.wake_time:.2f} с")
        started = time.monotonic()
        handle_text(cfg, brain, speaker, text)
        say(f"Тайминг: текст → ответ = {time.monotonic() - started:.2f} с")
    except Exception as exc:
        say(f"Ошибка обработки команды: {exc}")
    finally:
        listener.finish()


def make_icon_image():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (64, 64), (24, 28, 36))
    draw = ImageDraw.Draw(image)
    draw.ellipse((6, 6, 58, 58), fill=(70, 130, 220))
    draw.text((22, 16), "M", fill="white")
    return image


def make_tray(speaker: Speaker):
    import pystray

    def toggle(_icon):
        listener.set_paused(not listener.paused)
        say("Пауза" if listener.paused else "Продолжаю слушать")

    def test_voice(_icon):
        if not ANNOUNCE_LOCK.locked() and not listener.busy:
            threading.Thread(target=announce, args=(speaker, "Марк на связи."), daemon=True).start()

    def quit_app(_icon):
        say("Выход по запросу из трея")
        stop_event.set()
        _icon.stop()

    return pystray.Icon(
        "Марк",
        make_icon_image(),
        "Марк — голосовой помощник",
        menu=pystray.Menu(
            pystray.MenuItem("Пауза / Продолжить", toggle),
            pystray.MenuItem("Проверить голос", test_voice),
            pystray.MenuItem("Выход", quit_app),
        ),
    )


def simulate(cfg: Config, path: Path) -> None:
    """Одна команда через настоящий автомат захвата, без ожидания в реальном времени."""
    global listener
    data = read_audio(path)
    listener = Listener(cfg, WakeStream(cfg))
    transcriber, brain, speaker = Transcriber(cfg), Brain(cfg), Speaker(cfg)
    # Даём Sherpa распознать хвост, а затем завершаем VAD даже при коротком WAV.
    padding = int((max(4.0, float(cfg["wake_silence"])) + 1) * RATE)
    data = np.pad(data, (0, padding))
    for offset in range(0, len(data), BLOCK):
        listener.feed(data[offset : offset + BLOCK], offset / RATE)
        if listener.busy:
            listener.wake_time = 0.0  # виртуальные часы не сравниваем с monotonic()
            process_command(cfg, transcriber, brain, speaker)
            break
    else:
        say("Команда не обнаружена в записи.")
    say("Имитация завершена")


def test_wake_file(cfg: Config, path: Path) -> None:
    wake = WakeStream(cfg)
    data = np.pad(read_audio(path), (0, RATE))
    trigger = wake_pattern(cfg["wake_word"])
    text = ""
    found = False
    for offset in range(0, len(data), BLOCK):
        text = wake.feed(data[offset : offset + BLOCK]) or text
        found = bool(trigger.search(text))
        if found:
            break
    print(f"Распознано: {text!r}")
    print(f"Слово «{cfg['wake_word']}» найдено: {found}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Марк — фоновый помощник")
    parser.add_argument("--test-wake", help="проверить слово-триггер на WAV-файле")
    parser.add_argument("--simulate", help="прогнать WAV через весь конвейер демона")
    parser.add_argument("--do", help="выполнить одну текстовую команду")
    parser.add_argument("--dry-run", action="store_true", help="только показать, что должно выполниться")
    args = parser.parse_args()

    global DRY_RUN
    DRY_RUN = args.dry_run

    cfg = Config.load()
    setup_logging(cfg)

    if args.test_wake:
        test_wake_file(cfg, Path(args.test_wake))
        return 0
    if args.simulate:
        simulate(cfg, Path(args.simulate))
        return 0
    if args.do:
        intent = parse_intent(strip_wake(args.do, cfg), cfg) if cfg.get("skills_enabled", True) else None
        if args.dry_run or intent:
            handle_text(cfg, None, Speaker(cfg), args.do)
        else:
            ensure_server(cfg)
            handle_text(cfg, Brain(cfg), Speaker(cfg), args.do)
        return 0

    from desktop_instance import start_instance

    if not start_instance(stop_event):
        say("Марк уже запущен")
        return 0
    say(f"=== Запуск Марка (PID {os.getpid()}) ===")
    server_proc = ensure_server(cfg)

    global listener
    stream = icon = None
    try:
        wake = WakeStream(cfg)
        listener = Listener(cfg, wake)
        transcriber = Transcriber(cfg)
        brain = Brain(cfg)
        speaker = Speaker(cfg)
        ReminderScheduler(speaker)
        if cfg.get("warmup", True):
            say(f"Прогрев модели: {brain.warmup():.2f} с")

        stream = listener.start()
        say("Марк слушает. Скажите «Марк, ...»")
        icon = make_tray(speaker)
        threading.Thread(target=icon.run, daemon=True).start()

        next_check = time.monotonic() + 15
        while not stop_event.is_set():
            process_command(cfg, transcriber, brain, speaker)
            if not stop_event.is_set() and time.monotonic() >= next_check:
                if server_proc is None or server_proc.poll() is not None:
                    server_proc = ensure_server(cfg)
                next_check = time.monotonic() + 15
    except KeyboardInterrupt:
        say("Остановка")
    finally:
        stop_event.set()
        try:
            if stream is not None:
                try:
                    stream.stop()
                finally:
                    stream.close()
        finally:
            try:
                if listener is not None:
                    listener.close()
                if icon is not None:
                    icon.stop()
            finally:
                if server_proc is not None and server_proc.poll() is None:
                    server_proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
