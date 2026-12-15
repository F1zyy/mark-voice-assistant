"""Первое ядро голосового помощника: микрофон -> текст -> LLM -> голос.

Запуск:
    python jarvis_core.py --check              проверить всё ли готово
    python jarvis_core.py --text "Привет"      проверить мозг и голос без микрофона
    python jarvis_core.py --mic                говорить в микрофон
    python jarvis_core.py --file запись.wav    распознать готовый файл
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import io
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

DEFAULT_CONFIG = {
    "lm_studio_url": "http://127.0.0.1:1234/v1",
    "lm_model": "",
    "request_timeout": 60,
    "enable_thinking": False,
    "whisper_model": "small",
    "whisper_device": "cpu",
    "whisper_compute_type": "int8",
    "whisper_beam_size": 5,
    "whisper_prompt": "",
    "denoise_enabled": False,
    "denoise_level": "light",
    "denoise_mode": "off",
    "vad_trim": False,
    "vad_threshold": 0.5,
    "ack_sound": False,
    "warmup": True,
    "stream_answers": True,
    "server_host": "127.0.0.1",
    "server_port": 8765,
    "server_token": "",
    "allow_legacy_query_token": True,
    "search_engine": "google",
    "browser_path": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "chrome_debug_port": 9222,
    "memory_enabled": True,
    "notes_dir": str(Path.home() / "Documents" / "MarkNotes"),
    "notes_index": "notes_index.json",
    "notes_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "language": "ru",
    "wake_word": "Марк",
    "wake_model": "models/sherpa-stream-ru2",
    "wake_threshold": 0.015,
    "wake_silence": 0.9,
    "wake_max_seconds": 12,
    "log_file": "mark.log",
    "skills_enabled": True,
    "screenshot_dir": str(Path.home() / "Pictures" / "Mark"),
    "app_index": "app_index.json",
    "aliases": {},
    "search_folders": [str(Path.home() / folder) for folder in ("Documents", "Downloads", "Desktop")],
    "allowed_apps": {
        "блокнот": "notepad.exe",
        "калькулятор": "calc.exe",
        "браузер": "msedge.exe",
        "проводник": "explorer.exe",
    },
    "piper_exe": "",
    "piper_length_scale": 1.05,
    "piper_noise_scale": 0.5,
    "piper_noise_w_scale": 0.6,
    "piper_sentence_silence": 0.0,
    "speech_title": "сэр",
    "append_title": True,
    "piper_model": "",
    "sample_rate": 16000,
    "record_max_seconds": 15,
    "silence_threshold": 0.015,
    "silence_duration": 0.9,
    "system_prompt": (
        "Ты — Марк, голосовой помощник в стиле Джарвиса. Отвечай на русском кратко, "
        "по-человечески и уверенно. Подтверждай выполненное действие одной фразой и "
        "добавляй короткую деталь вместо сухого «Готово». Если задачу выполнить нельзя — "
        "вежливо объясни причину и предложи выход. Не используй markdown, списки и эмодзи: "
        "ответ читают вслух. При вызове инструментов: «тише» = direction down, "
        "«громче» = up, «выключи звук» = mute, «включи звук» = unmute. "
        "«Сделай тише только браузер» означает set_app_volume с direction down."
    ),
}


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def piper_data_dir() -> Path:
    """espeak-ng — C-библиотека: не читает пути с кириллицей.

    Держим копию данных в обычной ASCII-папке во временном каталоге.
    """
    try:
        import piper_tts
    except ImportError:
        import piper as piper_tts

    source = Path(piper_tts.__file__).resolve().parent / "espeak-ng-data"
    if str(source).isascii():
        return source
    target = Path(tempfile.gettempdir()) / "jarvis-espeak-ng-data"
    if not target.exists():
        shutil.copytree(source, target)
    return target


class Config(dict):
    @classmethod
    def load(cls) -> "Config":
        cfg = cls(DEFAULT_CONFIG)
        if CONFIG_PATH.exists():
            try:
                user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                cfg.update(user)
            except json.JSONDecodeError as exc:
                log(f"Внимание: config.json повреждён ({exc}). Использую настройки по умолчанию.")
        else:
            CONFIG_PATH.write_text(
                json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            log(f"Создан config.json — при желании отредактируйте его.")
        return cfg


class Transcriber:
    def __init__(self, cfg: Config):
        from faster_whisper import WhisperModel

        log(f"Загружаю распознавание речи: {cfg['whisper_model']} ({cfg['whisper_device']})")
        self.model = WhisperModel(
            cfg["whisper_model"],
            device=cfg["whisper_device"],
            compute_type=cfg["whisper_compute_type"],
        )
        self.language = cfg["language"]
        self.beam_size = int(cfg.get("whisper_beam_size", 2))
        self.prompt = cfg.get("whisper_prompt", "") or None

    def transcribe(self, wav_path: str | np.ndarray) -> str:
        """Путь к файлу или нормализованный моно PCM float32, 16 кГц, без временного WAV."""
        segments, _info = self.model.transcribe(
            wav_path,
            language=self.language,
            vad_filter=True,
            beam_size=self.beam_size,
            initial_prompt=self.prompt,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()


def valid_tool_arguments(tools: list[dict], name: str, arguments: dict) -> bool:
    """Check the flat function schemas shared by the desktop and phone clients."""
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        return False
    for tool in tools:
        function = tool["function"]
        if function["name"] != name:
            continue
        schema = function.get("parameters", {})
        props = schema.get("properties", {})
        required = schema.get("required", [])
        if set(required) - arguments.keys() or arguments.keys() - props.keys():
            return False
        for key, value in arguments.items():
            field = props[key]
            expected = {"string": str, "boolean": bool, "integer": int}.get(field.get("type"))
            if type(value) is not expected:  # In particular, True is not the integer 1.
                return False
            if isinstance(value, str) and key in required and not value.strip():
                return False
            if "enum" in field and value not in field["enum"]:
                return False
            if type(value) is int and not field.get("minimum", value) <= value <= field.get("maximum", value):
                return False
        return True
    return False


def _unique_arguments(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate argument")
    return result


def _parse_call(calls, tools: list[dict]) -> tuple[str, dict] | None:
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        return None
    function = calls[0].get("function")
    if calls[0].get("type", "function") != "function" or not isinstance(function, dict):
        return None
    name, args = function.get("name"), function.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args, object_pairs_hook=_unique_arguments)
        except (ValueError, RecursionError):
            return None
    return (name, dict(args)) if valid_tool_arguments(tools, name, args) else None


# A stream may split either delimiter across chunks or end mid-thought.
_THINK = re.compile(r"<think>.*?(?:</think>|\Z)", re.I | re.S)
_CALL_TEXT = re.compile(r"^\s*[a-z_]+\s*\{", re.I)
_ASK_AGAIN = "Не удалось разобрать команду. Уточните, пожалуйста."


class _ModelUnavailable(RuntimeError):
    """Retrying without streaming would only double the wait."""


class _StreamUnsupported(RuntimeError):
    """Retry as plain JSON only when the server explicitly rejects streaming."""


class Brain:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.url = cfg["lm_studio_url"].rstrip("/") + "/chat/completions"
        self.model = self._resolve_model()
        self.history = [{"role": "system", "content": cfg["system_prompt"]}]
        self._use_qwen_options = not cfg["enable_thinking"]

    def _resolve_model(self) -> str:
        configured = self.cfg.get("lm_model")
        if configured:
            return configured
        try:
            import requests

            response = requests.get(
                self.cfg["lm_studio_url"].rstrip("/") + "/models", timeout=5
            )
            response.raise_for_status()
            models = response.json().get("data", [])
            if models:
                model_id = models[0]["id"]
                log(f"LM Studio: использую модель {model_id}")
                return model_id
        except Exception:
            pass
        return "local-model"

    def _request(self, messages, tools, max_tokens, *, stream):
        import requests

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if tools:
            payload.update(tools=tools, tool_choice="auto")
        timeout = float(self.cfg["request_timeout"])

        def send(body):
            return requests.post(
                self.url, json=body, timeout=(min(5, timeout), timeout),
                stream=stream, allow_redirects=False,
            )

        try:
            if self._use_qwen_options:
                response = send(dict(payload, enable_thinking=False, chat_template_kwargs={"enable_thinking": False}))
                if response.status_code == 400:
                    # Only drop Qwen-specific flags. Do not silently drop requested tools.
                    response.close()
                    response = send(payload)
                    if response.status_code == 200:
                        self._use_qwen_options = False
            else:
                response = send(payload)
        except requests.exceptions.Timeout as exc:
            raise _ModelUnavailable("Сервер модели не ответил вовремя.") from exc
        except requests.exceptions.RequestException as exc:
            raise _ModelUnavailable("Нет связи с сервером модели.") from exc
        if response.status_code != 200:
            status = response.status_code
            response.close()
            message = f"Сервер модели вернул ошибку HTTP {status}."
            if stream and status in (400, 406, 415, 422, 501):
                raise _StreamUnsupported(message)
            raise _ModelUnavailable(message)
        return response

    def _post(
        self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 400
    ) -> dict:
        with self._request(messages, tools, max_tokens, stream=False) as response:
            try:
                choice = response.json()["choices"][0]
                message = choice["message"]
                reason = choice.get("finish_reason")
                if not isinstance(message, dict) or (reason not in (None, "stop", "tool_calls")
                        and not (max_tokens == 1 and reason == "length" and not message.get("tool_calls"))):
                    raise ValueError
                return message
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise RuntimeError("Некорректный или незавершённый ответ сервера модели.") from exc

    @staticmethod
    def _clean(content: str | None) -> str:
        return _THINK.sub("", content).strip() if isinstance(content, str) else ""

    def warmup(self) -> float:
        started = time.monotonic()
        try:
            self._post([{"role": "user", "content": "Привет"}], max_tokens=1)
        except Exception as exc:
            log(f"Прогрев не удался: {type(exc).__name__}")
        return time.monotonic() - started

    def ask(self, text: str) -> str:
        message = self._post(self.history + [{"role": "user", "content": text}])
        answer = self._clean(message.get("content")) or _ASK_AGAIN
        self._remember(text, answer)
        return answer

    def _answer(self, messages, tools, executor, message) -> tuple[str, list[dict]]:
        """Exactly one execution per turn; never let a tool result trigger another action."""
        calls = message.get("tool_calls")
        if calls is None or calls == []:
            answer = self._clean(message.get("content"))
            if not answer or _CALL_TEXT.match(answer):
                return _ASK_AGAIN, []
            return answer, []
        command = _parse_call(calls, tools)
        if command is None:
            return _ASK_AGAIN, []
        name, arguments = command
        result = str(executor(name, arguments))
        actions = [{"name": name, "args": arguments, "result": result}]
        # Most executors already return a concise, accurate spoken result. A second
        # model call adds latency and can incorrectly turn a refusal into success.
        if name != "search_notes" or len(result) <= 300 or result.startswith(("Ошибка", "Отклонено", "Без выполнения")):
            return result or "Нет подтверждения выполнения.", actions

        # A long search response benefits from a short spoken summary, not more tools.
        call_id = calls[0].get("id") or "call_0"
        followup = messages + [
            {"role": "assistant", "content": "", "tool_calls": [dict(calls[0], id=call_id)]},
            {"role": "tool", "tool_call_id": call_id, "content": result},
        ]
        try:
            final = self._post(followup, max_tokens=160)
            summary = "" if final.get("tool_calls") else self._clean(final.get("content"))
            if _CALL_TEXT.match(summary):
                summary = ""
        except RuntimeError:
            summary = ""
        return summary or result[:300], actions

    def ask_with_tools(self, text: str, tools: list[dict], executor) -> tuple[str, list[dict]]:
        messages = self.history + [{"role": "user", "content": text}]
        message = self._post(messages, tools=tools)
        answer, actions = self._answer(messages, tools, executor, message)
        self._remember(text, answer)
        return answer, actions

    def _stream_deltas(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 400):
        import requests

        with self._request(messages, tools, max_tokens, stream=True) as response:
            response.encoding = "utf-8"
            try:
                for line in response.iter_lines(decode_unicode=True):
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    chunk = json.loads(data, object_pairs_hook=_unique_arguments)
                    if "error" in chunk:
                        raise ValueError
                    choices = chunk["choices"]
                    if not choices:  # Usage data.
                        continue
                    choice = choices[0]
                    yield choice.get("delta") or {}
                    reason = choice.get("finish_reason")
                    if reason in ("stop", "tool_calls"):
                        return
                    if reason:
                        raise ValueError
            except requests.exceptions.RequestException as exc:
                raise _ModelUnavailable("Соединение с моделью прервано.") from exc
            except (KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                raise RuntimeError("Некорректный ответ сервера модели.") from exc
        raise RuntimeError("Сервер модели не завершил ответ.")

    def ask_stream_with_tools(self, text: str, tools: list[dict], executor, on_sentence) -> tuple[str, list[dict]]:
        """Speak complete sentences as they arrive, but only dispatch complete tool calls."""
        messages = self.history + [{"role": "user", "content": text}]
        content = ""
        spoken = 0
        calls: dict[int, dict] = {}
        try:
            for delta in self._stream_deltas(messages, tools):
                parts = delta.get("tool_calls")
                if parts is not None and (not isinstance(parts, list) or len(parts) > 1):
                    raise ValueError
                for part in parts or []:
                    index = part.get("index", 0)
                    if type(index) is not int or index != 0:
                        raise ValueError
                    call = calls.setdefault(index, {"function": {"name": "", "arguments": ""}})
                    if part.get("id"):
                        if "id" in call and call["id"] != part["id"]:
                            raise ValueError
                        call["id"] = part["id"]
                    if part.get("type") not in (None, "function"):
                        raise ValueError
                    call["type"] = "function"
                    fragment = part.get("function") or {}
                    for key in ("name", "arguments"):
                        call["function"][key] += fragment.get(key) or ""
                content += delta.get("content") or ""
                if calls or not content:
                    continue
                visible = _THINK.sub("", content).lstrip()
                if _CALL_TEXT.match(visible):
                    continue
                offset = spoken
                for boundary in re.finditer(r"(?<=[.!?])\s+", visible[offset:]):
                    sentence = visible[spoken:offset + boundary.start()].strip()
                    if sentence:
                        on_sentence(sentence)
                    spoken = offset + boundary.end()
        except _StreamUnsupported:
            return self.ask_with_tools(text, tools, executor)
        except (RuntimeError, ValueError, TypeError, AttributeError) as exc:
            if not spoken and not calls and isinstance(exc, _ModelUnavailable):
                raise
            # A broken stream must not replay spoken content or dispatch a partial call.
            answer = self._clean(content)[:spoken].strip()
            tail = "Ответ прервался. Повторите, пожалуйста."
            on_sentence(tail)
            answer = f"{answer} {tail}".strip()
            self._remember(text, answer)
            return answer, []

        message = {"content": content, "tool_calls": list(calls.values())}
        answer, actions = self._answer(messages, tools, executor, message)
        leftover = answer if calls else answer[spoken:].strip()
        if leftover:
            on_sentence(leftover)
        self._remember(text, answer)
        return answer, actions

    def _remember(self, text: str, answer: str) -> None:
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": answer})
        if len(self.history) > 15:
            self.history = self.history[:1] + self.history[-14:]


class Speaker:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.voice = None
        if not cfg["piper_model"]:
            log("Piper не настроен — ответ будет только текстом.")
            return
        if not Path(cfg["piper_model"]).exists():
            log(f"Внимание: модель Piper не найдена: {cfg['piper_model']}")
            return
        if cfg["piper_exe"]:
            return  # используем внешний exe-файл при вызове
        try:
            try:
                from piper_tts import PiperVoice
            except ImportError:
                from piper import PiperVoice

            log(f"Загружаю голос Piper: {cfg['piper_model']}")
            self.voice = PiperVoice.load(
                cfg["piper_model"], espeak_data_dir=str(piper_data_dir())
            )
        except Exception as exc:
            log(f"Не удалось загрузить Piper ({exc}). Ответ будет текстом.")

    def _syn_config(self):
        """Параметры подачи: темп, ровность, паузы между предложениями."""
        try:
            from piper_tts.config import SynthesisConfig
        except ImportError:
            try:
                from piper.config import SynthesisConfig
            except ImportError:
                return None
        kwargs = {}
        for key, parameter in (
            ("piper_length_scale", "length_scale"),
            ("piper_noise_scale", "noise_scale"),
            ("piper_noise_w_scale", "noise_w_scale"),
        ):
            value = self.cfg.get(key)
            if value is not None:
                kwargs[parameter] = float(value)
        # До появления piper_tts этот параметр отсутствовал в piper.config.
        silence = self.cfg.get("piper_sentence_silence")
        if silence is not None and hasattr(SynthesisConfig, "sentence_silence"):
            kwargs["sentence_silence"] = float(silence)
        return SynthesisConfig(**kwargs) if kwargs else None

    def _with_title(self, text: str) -> str:
        """Добавить «сэр» в конец каждого озвучиваемого предложения."""
        if not self.cfg.get("append_title", False):
            return text
        title = self.cfg.get("speech_title", "сэр")
        parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]
        result = []
        for part in parts:
            part = part.rstrip(",.;:!?")
            result.append(f"{part}, {title}.")
        return " ".join(result)

    def _render(self, text: str) -> bytes:
        if self.cfg["piper_exe"]:
            # Внешнему Piper нужен путь; встроенный голос работает прямо в памяти.
            with tempfile.TemporaryDirectory(prefix="mark-tts-") as directory:
                path = Path(directory) / "speech.wav"
                subprocess.run(
                    [self.cfg["piper_exe"], "--model", self.cfg["piper_model"], "--output_file", str(path)],
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    check=True,
                    timeout=float(self.cfg.get("request_timeout", 60)),
                )
                return path.read_bytes()
        if self.voice is None:
            raise RuntimeError("Piper не загружен")
        data = io.BytesIO()
        with wave.open(data, "wb") as wav_file:
            if hasattr(self.voice, "synthesize_wav"):
                self.voice.synthesize_wav(text, wav_file, syn_config=self._syn_config())
            else:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(self.voice.config.sample_rate)
                self.voice.synthesize(text, wav_file)
        return data.getvalue()

    def synthesize_bytes(self, text: str) -> bytes | None:
        """Один и тот же WAV для WebSocket и динамиков."""
        if not self.cfg["piper_model"] or not text.strip():
            return None
        try:
            return self._render(self._with_title(text))
        except Exception as exc:
            log(f"Ошибка синтеза речи: {exc}")
            return None

    def speak(self, text: str) -> None:
        audio = self.synthesize_bytes(text)
        if not audio:
            return
        try:
            self._play(io.BytesIO(audio))
        except Exception as exc:
            log(f"Ошибка воспроизведения голоса: {exc}")

    @staticmethod
    def _play(wav_file: io.BytesIO) -> None:
        import sounddevice as sd
        import soundfile as sf

        data, samplerate = sf.read(wav_file, dtype="float32")
        sd.play(data, samplerate)
        sd.wait()


def record_audio(cfg: Config) -> np.ndarray:
    """Запись с микрофона: говорим, пока не наступит тишина или не выйдет лимит времени."""
    import numpy as np
    import sounddevice as sd
    from voice_input import to_mono_16k

    audio_queue: queue.Queue = queue.Queue(maxsize=64)

    import threading
    overflow = threading.Event()

    def callback(indata, frames, time_info, status):
        try:
            audio_queue.put_nowait((indata[:, 0].copy(), status))
        except queue.Full:
            overflow.set()

    samplerate = int(cfg["sample_rate"])
    log("Слушаю... (говорите; запись остановится сама после тишины)")
    chunks = []
    started = False
    silence_time = 0.0
    start = time.monotonic()

    with sd.InputStream(samplerate=samplerate, channels=1, dtype="float32", callback=callback):
        while True:
            elapsed = time.monotonic() - start
            if elapsed >= cfg["record_max_seconds"]:
                log("Достигнут лимит времени записи.")
                break
            try:
                chunk, status = audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if status or overflow.is_set():
                raise RuntimeError("Прерван поток с микрофона. Повторите команду.")
            chunks.append(chunk)
            level = float(np.max(np.abs(chunk)))
            if level > cfg["silence_threshold"]:
                started = True
                silence_time = 0.0
            elif started:
                silence_time += len(chunk) / samplerate
                if silence_time >= cfg["silence_duration"]:
                    break

    if not chunks:
        raise RuntimeError("Микрофон не вернул данных.")

    audio = np.concatenate(chunks, axis=0)
    log(f"Записано {len(audio) / samplerate:.1f} с.")
    return to_mono_16k(audio, samplerate)


def check(cfg: Config) -> None:
    log("=== Проверка окружения ===")
    log(f"Python: {sys.version.split()[0]}")

    for module in ("faster_whisper", "requests", "sounddevice", "soundfile", "numpy", "piper"):
        spec = importlib.util.find_spec(module)
        if module == "piper" and spec is None:
            spec = importlib.util.find_spec("piper_tts")
        log(f"{'OK  ' if spec else 'НЕТ '} {module}")

    try:
        import requests

        url = cfg["lm_studio_url"].rstrip("/") + "/models"
        response = requests.get(url, timeout=5)
        models = response.json().get("data", [])
        log(f"OK   LM Studio отвечает, моделей: {len(models)}")
        for item in models:
            log(f"     - {item.get('id')}")
    except Exception as exc:
        log(f"НЕТ  LM Studio: {exc}")

    if cfg["piper_exe"] or cfg["piper_model"]:
        log(f"Piper: {'exe' if cfg['piper_exe'] else 'модуль'}, модель={cfg['piper_model']}")
    else:
        log("Piper: не настроен (ответ только текстом)")

    try:
        import sounddevice as sd

        devices = sd.query_devices()
        log(f"OK   Устройства вывода/ввода найдены: {len(devices)}")
    except Exception as exc:
        log(f"НЕТ  Аудиоустройства: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ядро голосового помощника (ПК)")
    parser.add_argument("--check", action="store_true", help="проверить готовность")
    parser.add_argument("--mic", action="store_true", help="говорить в микрофон (режим по умолчанию)")
    parser.add_argument("--text", help="ввести фразу текстом вместо микрофона")
    parser.add_argument("--file", help="распознать существующий WAV-файл")
    parser.add_argument("--no-voice", action="store_true", help="не произносить ответ")
    args = parser.parse_args()

    cfg = Config.load()

    if args.check:
        check(cfg)
        return 0

    try:
        if args.text:
            text = args.text
        elif args.file:
            text = Transcriber(cfg).transcribe(args.file)
        else:
            audio = record_audio(cfg)
            text = Transcriber(cfg).transcribe(audio)

        if not text:
            log("Ничего не распознано. Попробуйте ещё раз или ближе к микрофону.")
            return 0

        log(f"Вы: {text}")
        answer = Brain(cfg).ask(text)
        log(f"Марк: {answer}")

        if not args.no_voice:
            Speaker(cfg).speak(answer)
        return 0

    except KeyboardInterrupt:
        log("Прервано.")
        return 130
    except RuntimeError as exc:
        log(f"Ошибка: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
