"""Потоковый вход Марка: микрофон → ограниченная очередь → wake/VAD → команда."""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from audio_utils import NoiseSuppressor, StreamingVAD, denoise_gtcrn, trim_speech

LOG = logging.getLogger("mark")
ROOT = Path(__file__).resolve().parent
RATE = 16000
BLOCK = RATE // 10


def wake_pattern(word: str) -> re.Pattern:
    word = word.strip()
    if not word:
        raise ValueError("Укажите непустое слово-триггер")
    return re.compile(r"(?<!\w)" + re.escape(word) + r"(?!\w)", re.I)


def read_audio(path: Path) -> np.ndarray:
    """Привести WAV (в том числе стерео) к моно, 16 кГц, float32."""
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float32")
    return to_mono_16k(data, rate)


def to_mono_16k(data: np.ndarray, rate: int) -> np.ndarray:
    if data.ndim == 2:
        data = data.mean(axis=1)
    if rate != RATE and data.size:
        target = np.arange(round(data.size * RATE / rate)) * rate / RATE
        data = np.interp(target, np.arange(data.size), data).astype("float32")
    return data


class WakeStream:
    """Sherpa получает сами отсчёты, без создания 16 000 Python-чисел в секунду."""

    def __init__(self, cfg):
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
            sample_rate=RATE,
            decoding_method="greedy_search",
            enable_endpoint_detection=True,
        )
        self.reset()

    def feed(self, samples: np.ndarray) -> str:
        self.stream.accept_waveform(RATE, samples)
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        text = self.recognizer.get_result(self.stream)
        if self.recognizer.is_endpoint(self.stream):
            self.reset()  # не накапливаем расшифровку за весь день
        return text

    def reset(self) -> None:
        self.stream = self.recognizer.create_stream()


def play_ack() -> None:
    import sounddevice as sd

    t = np.arange(1600) / RATE
    tone = (0.12 * np.sin(2 * np.pi * 880 * t) * np.exp(-t * 30)).astype("float32")
    try:
        sd.play(tone, RATE)
        sd.wait()
    except Exception as exc:
        LOG.warning("Не удалось воспроизвести подтверждение: %s", exc)


class Listener:
    block = BLOCK

    def __init__(self, cfg, wake: WakeStream):
        self.cfg = cfg
        self.wake = wake
        self.trigger = wake_pattern(cfg["wake_word"])
        self.frames: queue.Queue = queue.Queue(maxsize=10)  # максимум 1 с даже при перегрузке
        self.queue: queue.Queue = queue.Queue(maxsize=1)
        self.closed = threading.Event()
        self.dropped = 0
        self.worker = threading.Thread(target=self._run, name="mark-wake", daemon=True)
        self.paused = self.busy = self.speaking = False
        self.generation = self._active = object()
        self.capture: list[np.ndarray] | None = None
        self.last_voice = None
        self.wake_time = 0.0
        self.history: deque = deque(maxlen=8)
        self.vad = StreamingVAD(float(cfg.get("vad_threshold", 0.5)))
        level = cfg.get("denoise_level", "light")
        self.denoise_mode = cfg.get("denoise_mode", "auto") if cfg.get("denoise_enabled") else "off"
        self.denoise = (
            NoiseSuppressor(level=level)
            if self.denoise_mode not in ("off", "auto", "gtcrn") and level != "off"
            else None
        )

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.generation = object()

    def set_speaking(self, speaking: bool) -> None:
        self.speaking = speaking
        if speaking and not self.busy:
            self.generation = object()

    def callback(self, indata, frames, time_info, status) -> None:
        """PortAudio не ждёт распознаватель, запись лога или освобождение очереди."""
        generation = self.generation
        if self.paused or self.busy or self.speaking or self.closed.is_set():
            return
        if status:
            self.dropped += 1
            self.generation = object()  # разрыв потока: не склеивать разные части команды
            return
        try:
            self.frames.put_nowait((generation, time.monotonic(), indata[:, 0].copy()))
        except queue.Full:
            self.dropped += 1
            self.generation = object()

    def _run(self) -> None:
        seen_drops = 0
        while not self.closed.is_set():
            try:
                generation, timestamp, samples = self.frames.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                if generation is not self.generation or self.busy or self.speaking or self.paused:
                    continue
                if self.dropped != seen_drops:
                    LOG.warning("Разрывы аудиопотока: %d. Запись сброшена.", self.dropped - seen_drops)
                    seen_drops = self.dropped
                if generation is not self._active:
                    self.capture = None
                    self.history.clear()
                    self.wake.reset()
                    self._active = generation
                self.feed(samples, timestamp)
            except Exception:
                LOG.exception("Ошибка обработки микрофона; текущая команда отброшена")
                self.generation = object()
            finally:
                self.frames.task_done()

    def feed(self, samples: np.ndarray, now: float) -> None:
        """Один и тот же автомат для микрофона и записи с виртуальными часами."""
        if self.capture is None:
            self.history.append(samples)
            if self.trigger.search(self.wake.feed(samples)):
                self.capture = list(self.history)  # блок с триггером уже здесь
                self.history.clear()
                self.wake_time = now
                self.last_voice = None
                self.vad.reset()
                self.wake.reset()
                LOG.info("Слово-триггер услышано, записываю команду...")
                if self.cfg.get("ack_sound", False):
                    threading.Thread(target=play_ack, daemon=True).start()
            return

        self.capture.append(samples)
        if self.vad.is_speech(samples) or np.max(np.abs(samples)) > self.cfg["wake_threshold"] * 2:
            self.last_voice = now
        silent = self.last_voice is not None and now - self.last_voice >= self.cfg["wake_silence"]
        waiting = self.last_voice is None and now - self.wake_time >= 4
        if not (silent or waiting or now - self.wake_time >= self.cfg["wake_max_seconds"]):
            return

        audio = np.concatenate(self.capture)
        self.capture = None
        if self._active is self.generation and not self.closed.is_set():
            self.busy = True
            self.queue.put_nowait((self._active, audio))

    def finish(self) -> None:
        self.generation = object()  # не слушать блоки, оставшиеся в очереди до ответа
        self.busy = False
        self.queue.task_done()

    def prepare(self, audio: np.ndarray) -> np.ndarray:
        if self.cfg.get("vad_trim", False):
            audio = trim_speech(audio, RATE, pad_ms=500)
        if self.denoise_mode in ("auto", "gtcrn"):
            cleaned = denoise_gtcrn(audio, RATE)
            if cleaned is not None:
                audio = cleaned
        elif self.denoise is not None:
            self.denoise.update_noise(audio)
            audio = self.denoise.process(audio)
        return np.ascontiguousarray(audio, dtype="float32")

    def start(self):
        import sounddevice as sd

        stream = sd.InputStream(
            samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=self.callback
        )
        try:
            stream.start()
            self.worker.start()
        except BaseException:
            stream.close()
            raise
        return stream

    def close(self) -> None:
        self.closed.set()
        if self.worker.is_alive():
            self.worker.join(timeout=2)
