r"""Марк — постоянно работающий голосовой помощник на ПК.

Запуск (без консоли):
    .venv\Scripts\pythonw.exe mark_daemon.py

Проверка слова-триггера на файле:
    .venv\Scripts\python.exe mark_daemon.py --test-wake models\test_voice.wav
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from collections import deque
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

from audio_utils import NoiseSuppressor, StreamingVAD, denoise_gtcrn, trim_speech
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
        requests.get(cfg["lm_studio_url"].rstrip("/") + "/models", timeout=1)
        return True
    except Exception:
        return False


def ensure_server(cfg: Config) -> subprocess.Popen | None:
    """Поднимает llama.cpp, если сервер ещё не отвечает."""
    if server_alive(cfg):
        return None

    exe = ROOT / "llama" / "llama-server.exe"
    model = ROOT / "models" / "Qwen3-4B-Q4_K_M.gguf"
    if not exe.exists() or not model.exists():
        say("ОШИБКА: не найден llama-server.exe или модель Qwen3-4B")
        return None

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_file = open(ROOT / "llama.log", "ab")
    args = [
        str(exe),
        "-m",
        str(model),
        "--host",
        "127.0.0.1",
        "--port",
        "1234",
        "--ctx-size",
        "4096" if cfg.get("low_memory", False) else "8192",
        "--parallel",
        "1" if cfg.get("low_memory", False) else "4",
        "--n-gpu-layers",
        "99",
    ]
    say("Запускаю локальный сервер модели...")
    proc = subprocess.Popen(
        args,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=flags,
        cwd=str(ROOT),
    )
    for _ in range(80):
        if server_alive(cfg):
            say("Сервер модели готов.")
            return proc
        time.sleep(0.5)
    say("ОШИБКА: сервер модели не поднялся за 40 секунд. Смотрите llama.log")
    return proc


class WakeStream:
    """Потоковое распознавание только для поиска слова «Марк»."""

    def __init__(self, cfg: Config):
        import sherpa_onnx

        base = ROOT / cfg.get("wake_model", "models/sherpa-stream-ru2")
        self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(base / "tokens.txt"),
            encoder=str(base / "encoder.int8.onnx"),
            decoder=str(base / "decoder.onnx"),
            joiner=str(base / "joiner.int8.onnx"),
            bpe_vocab=str(base / "bpe.model"),
            modeling_unit="bpe",
            num_threads=2,
            sample_rate=16000,
            decoding_method="greedy_search",
        )
        self.stream = self.recognizer.create_stream()

    def feed(self, samples: np.ndarray) -> str:
        self.stream.accept_waveform(16000, samples.astype("float32").tolist())
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        return self.recognizer.get_result(self.stream)

    def reset(self) -> None:
        self.stream = self.recognizer.create_stream()


def play_ack() -> None:
    """Короткий звук подтверждения, чтобы было видно, что Марк услышал."""
    import sounddevice as sd

    t = np.arange(1600) / 16000
    tone = (0.12 * np.sin(2 * np.pi * 880 * t) * np.exp(-t * 30)).astype("float32")
    try:
        sd.play(tone, 16000)
        sd.wait()
    except Exception as exc:
        say(f"Не удалось воспроизвести подтверждение: {exc}")


class Listener:
    def __init__(self, cfg: Config, wake: WakeStream):
        self.cfg = cfg
        self.wake = wake
        self.queue: queue.Queue[np.ndarray] = queue.Queue()
        self.paused = False
        self.busy = False
        self.capture: list[np.ndarray] | None = None
        self.capture_start = 0.0
        self.last_voice = 0.0
        self.wake_time = 0.0
        self.history: deque = deque(maxlen=8)  # ~0.8 с до слова-триггера
        self.block = 1600  # 0.1 с при 16 кГц
        self.vad = StreamingVAD(float(cfg.get("vad_threshold", 0.5)))
        level = cfg.get("denoise_level", "light")
        self.denoise = (
            NoiseSuppressor(level=level) if cfg.get("denoise_enabled", True) and level != "off" else None
        )
        self.denoise_mode = cfg.get("denoise_mode", "auto")

    def callback(self, indata, frames, time_info, status) -> None:
        if status:
            say(f"Предупреждение микрофона: {status}")
        if self.paused or self.busy:
            return  # микрофон «выключен», пока Марк отвечает

        samples = indata[:, 0].astype("float32")
        level = float(np.max(np.abs(samples))) if samples.size else 0.0
        now = time.monotonic()

        if self.capture is None:
            self.history.append(samples.copy())
            text = self.wake.feed(samples).lower()
            if self.cfg["wake_word"].lower() in text:
                self.capture = list(self.history)
                self.capture.append(samples.copy())
                self.capture_start = now
                self.wake_time = now
                self.last_voice = 0.0  # таймер тишины начнётся только с первой речи
                self.wake.reset()
                say("Слово-триггер услышано, записываю команду...")
                if self.cfg.get("ack_sound", True):
                    threading.Thread(target=play_ack, daemon=True).start()
            return

        self.capture.append(samples.copy())
        speech = self.vad.is_speech(samples)
        if speech or level > self.cfg["wake_threshold"] * 2:
            self.last_voice = now
        too_long = now - self.capture_start > self.cfg["wake_max_seconds"]
        silent = (
            now - self.last_voice > self.cfg["wake_silence"] if self.last_voice else False
        )
        # Если речь так и не началась — не ждём вечно.
        waiting_too_long = self.last_voice == 0.0 and now - self.capture_start > 4.0
        if silent or too_long or waiting_too_long:
            audio = np.concatenate(self.capture, axis=0)
            original_length = len(audio)
            if self.cfg.get("vad_trim", False):
                audio = trim_speech(audio, 16000, pad_ms=500)
            if self.denoise_mode in ("auto", "gtcrn"):
                cleaned = denoise_gtcrn(audio, 16000)
                if cleaned is not None:
                    audio = cleaned
            elif self.denoise is not None:
                self.denoise.update_noise(audio)
                audio = self.denoise.process(audio)
            if len(audio) != original_length:
                say(
                    f"Обработка звука: {original_length / 16000:.1f} с -> "
                    f"{len(audio) / 16000:.1f} с ({self.denoise_mode})"
                )
            self.capture = None
            self.busy = True  # микрофон выключен, пока Марк отвечает
            self.wake.reset()
            self.history.clear()
            self.queue.put(audio)

    def start(self) -> sd.InputStream:
        stream = sd.InputStream(
            samplerate=16000,
            channels=1,
            dtype="float32",
            blocksize=self.block,
            callback=self.callback,
        )
        stream.start()
        return stream


def strip_wake(text: str, cfg: Config) -> str:
    word = cfg["wake_word"].lower()
    result = re.sub(r"^\s*" + re.escape(word) + r"\b[\s,:\-]*", "", text.strip(), flags=re.I)
    return result.strip()


def _run_action(cfg: Config, name: str, arguments: dict) -> dict:
    result = execute_tool(name, arguments, cfg, dry_run=DRY_RUN)
    say(f"Действие: {name}({arguments}) -> {result}")
    return {"name": name, "args": arguments, "result": result}


def _action_allowed(name: str, text: str) -> bool:
    """Не выполнять действие, если во фразе нет подтверждающих слов."""
    low = text.lower()
    required = {
        "lock_screen": ("блокир", "экран"),
        "screenshot": ("скриншот", "снимок"),
        "set_volume": ("тиш", "громч", "звук", "выключ", "включ"),
        "media_control": ("пауз", "пауза", "продолж", "следующ", "предыдущ", "песн", "трек", "стоп"),
        "open_app": ("откр", "запуст"),
        "close_app": ("закр", "выключ"),
        "minimize_app": ("сверни", "свернуть", "минимизируй"),
        "set_app_volume": ("тиш", "громч", "звук", "громкост"),
        "open_path": ("папк", "файл", "откр"),
        "refresh_apps": ("обнов", "список"),
        "search_notes": ("найди", "писал", "заметк", "вспомни", "что я"),
        "get_note": ("заметк", "открой"),
        "recent_notes": ("заметк", "последн"),
        "add_note": ("добавь", "запиши", "сохрани"),
        "refresh_notes": ("обнов", "заметк"),
        "read_clipboard": ("буфер", "прочитай"),
        "write_clipboard": ("буфер", "скопируй"),
        "type_text": ("напечатай", "введи", "печатай"),
        "system_info": ("время", "дата", "память", "процессор", "загруз", "сколько"),
        "search_web": ("найди", "поиск", "интернете", "гугл", "google"),
        "add_reminder": ("напомни", "таймер", "будильник"),
        "list_reminders": ("напоминани", "список"),
        "cancel_reminder": ("отмени", "удали"),
    }
    words = required.get(name)
    if words is None:
        return True
    for token in re.findall(r"[a-zа-яё]+", low):
        for word in words:
            if word in token or token in word:
                return True
    try:
        from rapidfuzz import fuzz

        for token in re.findall(r"[a-zа-яё]+", low):
            for word in words:
                if fuzz.WRatio(token, word) >= 72:
                    return True
    except ImportError:
        pass
    return False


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
                    with ANNOUNCE_LOCK:
                        self.speaker.speak(f"Напоминание: {item['text']}")
            except Exception as exc:
                say(f"Ошибка напоминаний: {exc}")
            stop_event.wait(1)


class SpeechQueue:
    """Очередь предложений: озвучиваем, не блокируя чтение потока ответа."""

    def __init__(self, speaker: Speaker):
        self.speaker = speaker
        self.queue: queue.Queue[str] = queue.Queue()
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    def _run(self) -> None:
        while True:
            text = self.queue.get()
            try:
                with ANNOUNCE_LOCK:
                    self.speaker.speak(text)
            except Exception as exc:
                say(f"Ошибка озвучки: {exc}")
            finally:
                self.queue.task_done()

    def put(self, text: str) -> None:
        self.queue.put(text)

    def drain(self) -> None:
        self.queue.join()


def _textual_tool(answer: str) -> tuple[str, dict] | None:
    """Qwen3 иногда пишет вызов инструмента текстом вместо tool_calls."""
    match = re.match(r"^\s*([a-z_]+)\s*(\{.*\})\s*$", answer, re.S)
    if not match:
        return None
    name, raw = match.group(1), match.group(2)
    if name not in {tool["function"]["name"] for tool in TOOLS}:
        return None
    try:
        return name, json.loads(raw)
    except json.JSONDecodeError:
        return name, {}


def handle_text(cfg: Config, brain: Brain, speaker: Speaker, text: str) -> None:
    text = strip_wake(text, cfg)
    if not text:
        say("Команда не распознана")
        return
    say(f"Вы: {text}")
    started = time.monotonic()

    def executor(name: str, arguments: dict) -> str:
        if not _action_allowed(name, text):
            say(f"Отклонено: {name} — во фразе нет подтверждающих слов")
            return "Отклонено: действие не подтверждено фразой"
        return _run_action(cfg, name, arguments)["result"]

    spoken = {"count": 0}
    tts = SpeechQueue(speaker) if cfg.get("stream_answers", True) else None

    def on_sentence(sentence: str) -> None:
        if sentence.strip():
            spoken["count"] += 1
            if spoken["count"] == 1:
                say(f"Тайминг: текст → первый звук = {time.monotonic() - started:.2f} с")
            if tts is not None:
                tts.put(sentence.strip())

    actions: list[dict] = []
    if cfg.get("skills_enabled", True):
        if tts is not None:
            answer, actions = brain.ask_stream_with_tools(text, TOOLS, executor, on_sentence)
        else:
            answer, actions = brain.ask_with_tools(text, TOOLS, executor)
        if not actions:
            textual = _textual_tool(answer)
            if textual:
                name, arguments = textual
                if not _action_allowed(name, text):
                    answer = "Не уверен, что вы хотели именно это. Уточните, пожалуйста."
                else:
                    result = _run_action(cfg, name, arguments)["result"]
                    actions = [{"name": name, "args": arguments, "result": result}]
                    if name == "search_notes":
                        first = result.split("\n\n")[0]
                        answer = f"Нашёл в заметках. {first[:300]}"
                    elif name == "add_note":
                        answer = "Добавил в заметки."
                    elif name == "recent_notes":
                        answer = f"Последние заметки: {result[:300]}"
                    else:
                        try:
                            answer = brain.ask(
                                f"Результат инструмента {name}: {result}. Ответь кратко по-русски."
                            )
                        except Exception:
                            answer = result
        if not actions:
            # Запасной вариант: простые слова вместо вызова инструмента.
            intent = parse_intent(text, cfg)
            if intent:
                name, arguments = intent
                if _action_allowed(name, text):
                    actions = [_run_action(cfg, name, arguments)]
                    answer = f"Готово. {actions[0]['result']}"
        if not actions and any(
            phrase in answer.lower()
            for phrase in ("не стандартная команда", "неправильная команда", "не знаю команду")
        ):
            answer = "Не расслышал команду. Повторите, пожалуйста."
        if actions:
            last = actions[-1]
            result = str(last.get("result", ""))
            app = str((last.get("args") or {}).get("app", ""))
            if "не нашёл приложение" in result.lower():
                answer = (
                    f"Не могу открыть {app} — не нашёл его в списке. "
                    "Возможно, приложение не установлено. Скажите «обнови список приложений»."
                )
            elif "не нашёл файл" in result.lower():
                answer = "Не нашёл такой файл или папку. Уточните название."
            elif answer.strip().lower() in ("готово.", "готово", "ок", "ok", ""):
                answer = f"{result}. Что ещё?"
    else:
        answer = brain.ask(text)

    if tts is not None:
        tts.drain()
    say(f"Марк: {answer}")
    request_log.log_request(
        "pc",
        "WHISPER",
        text,
        "QWEN",
        actions[-1]["name"] if actions else "-",
        answer,
        time.monotonic() - started,
    )
    if spoken["count"] == 0 and answer:
        speaker.speak(answer)


def process_command(cfg: Config, transcriber: Transcriber, brain: Brain, speaker: Speaker) -> None:
    import soundfile as sf

    try:
        audio = listener.queue.get(timeout=1)
    except queue.Empty:
        return
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name
        sf.write(wav_path, audio, 16000)
        try:
            text = transcriber.transcribe(wav_path)
        finally:
            Path(wav_path).unlink(missing_ok=True)
        if listener.wake_time:
            say(f"Тайминг: слово → текст = {time.monotonic() - listener.wake_time:.2f} с")
        started = time.monotonic()
        handle_text(cfg, brain, speaker, text)
        say(f"Тайминг: текст → ответ = {time.monotonic() - started:.2f} с")
    except Exception as exc:
        say(f"Ошибка обработки команды: {exc}")
    finally:
        listener.busy = False


def make_icon_image():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (64, 64), (24, 28, 36))
    draw = ImageDraw.Draw(image)
    draw.ellipse((6, 6, 58, 58), fill=(70, 130, 220))
    draw.text((22, 16), "M", fill="white")
    return image


def make_tray(cfg: Config):
    import pystray

    def toggle(_icon):
        listener.paused = not listener.paused
        say("Пауза" if listener.paused else "Продолжаю слушать")

    def test_voice(_icon):
        try:
            Speaker(cfg).speak("Марк на связи.")
        except Exception as exc:
            say(f"Ошибка голоса: {exc}")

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
    """Прогнать WAV через весь конвейер демона (без микрофона)."""
    import soundfile as sf

    global listener
    wake = WakeStream(cfg)
    listener = Listener(cfg, wake)
    transcriber = Transcriber(cfg)
    brain = Brain(cfg)
    speaker = Speaker(cfg)

    data, sr = sf.read(str(path), dtype="float32")
    if sr != 16000:
        n = int(len(data) * 16000 / sr)
        data = np.interp(np.linspace(0, len(data), n), np.arange(len(data)), data).astype("float32")
    data = np.concatenate([data, np.zeros(16000, dtype="float32")])  # тишина в конце

    for offset in range(0, len(data), listener.block):
        chunk = data[offset : offset + listener.block]
        listener.callback(chunk[:, None], len(chunk), None, None)
        time.sleep(listener.block / 16000)  # подаём аудио в реальном времени

    deadline = time.monotonic() + 60
    while listener.busy and time.monotonic() < deadline:
        process_command(cfg, transcriber, brain, speaker)
    say("Имитация завершена")


def test_wake_file(cfg: Config, path: Path) -> None:
    import soundfile as sf

    wake = WakeStream(cfg)
    data, sr = sf.read(str(path), dtype="float32")
    if sr != 16000:
        n = int(len(data) * 16000 / sr)
        data = np.interp(np.linspace(0, len(data), n), np.arange(len(data)), data).astype("float32")
    stream = wake.recognizer.create_stream()
    for offset in range(0, len(data), 1600):
        stream.accept_waveform(16000, data[offset : offset + 1600].tolist())
        while wake.recognizer.is_ready(stream):
            wake.recognizer.decode_stream(stream)
    text = wake.recognizer.get_result(stream).lower()
    found = cfg["wake_word"].lower() in text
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
        ensure_server(cfg)
        handle_text(cfg, Brain(cfg), Speaker(cfg), args.do)
        return 0

    say(f"=== Запуск Марка (PID {os.getpid()}) ===")
    server_proc = ensure_server(cfg)

    global listener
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

    icon = make_tray(cfg)
    threading.Thread(target=icon.run, daemon=True).start()

    try:
        while not stop_event.is_set():
            if not server_alive(cfg):
                say("Сервер модели пропал, перезапускаю...")
                server_proc = ensure_server(cfg)
            process_command(cfg, transcriber, brain, speaker)
    except KeyboardInterrupt:
        say("Остановка")
    finally:
        stream.stop()
        stream.close()
        icon.stop()
        if server_proc and server_proc.poll() is None:
            server_proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
