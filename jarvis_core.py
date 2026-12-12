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
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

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
    "server_host": "0.0.0.0",
    "server_port": 8765,
    "server_token": "mark-2026",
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
    import piper_tts  # noqa: F401  (нужен только для поиска папки с данными)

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

    def transcribe(self, wav_path: str) -> str:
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


class Brain:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.url = cfg["lm_studio_url"].rstrip("/") + "/chat/completions"
        self.model = self._resolve_model()
        self.history = [{"role": "system", "content": cfg["system_prompt"]}]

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

    def _post(
        self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 400
    ) -> dict:
        import requests

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if not self.cfg["enable_thinking"]:
            # Qwen3: выключаем режим «подумать», чтобы ответ приходил быстрее.
            payload["enable_thinking"] = False
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        try:
            response = requests.post(self.url, json=payload, timeout=self.cfg["request_timeout"])
            if response.status_code == 400:
                # Сервер не знает часть параметров — повторяем без них.
                payload.pop("enable_thinking", None)
                payload.pop("chat_template_kwargs", None)
                if tools:
                    payload.pop("tools", None)
                    payload.pop("tool_choice", None)
                response = requests.post(
                    self.url, json=payload, timeout=self.cfg["request_timeout"]
                )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]
        except requests.exceptions.ConnectionError:
            raise RuntimeError("LM Studio не отвечает. Запустите сервер модели и попробуйте снова.")
        except requests.exceptions.Timeout:
            raise RuntimeError("LM Studio слишком долго отвечает (увеличьте request_timeout).")
        except (KeyError, IndexError) as exc:
            raise RuntimeError(f"Неожиданный ответ LM Studio: {exc}")

    @staticmethod
    def _clean(content: str | None) -> str:
        text = content or ""
        answer = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return answer or text.strip()

    def warmup(self) -> float:
        """Прогреть модель, чтобы первый ответ не был медленным."""
        import time

        started = time.monotonic()
        try:
            self._post([{"role": "user", "content": "Привет"}], max_tokens=1)
        except Exception as exc:
            log(f"Прогрев не удался: {exc}")
        return time.monotonic() - started

    def ask(self, text: str) -> str:
        message = self._post(self.history + [{"role": "user", "content": text}])
        answer = self._clean(message.get("content"))
        self._remember(text, answer)
        return answer

    def ask_with_tools(self, text: str, tools: list[dict], executor) -> tuple[str, list[dict]]:
        """Диалог с вызовами инструментов. Возвращает (ответ, список действий)."""
        messages = self.history + [{"role": "user", "content": text}]
        actions: list[dict] = []
        answer = ""
        message: dict = {}

        for _ in range(3):
            message = self._post(messages, tools=tools)
            calls = (message.get("tool_calls") or [])[:1]  # одна фраза — одно действие
            if not calls:
                answer = self._clean(message.get("content"))
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": calls,
                }
            )
            for call in calls:
                function = call.get("function") or {}
                name = function.get("name", "")
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                result = executor(name, arguments)
                actions.append({"name": name, "args": arguments, "result": result})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", "call_0"),
                        "content": str(result),
                    }
                )

        if not answer:
            answer = "Готово." if actions else ""
        self._remember(text, answer)
        return answer, actions

    def _stream_deltas(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 400):
        """Отправляет запрос с stream=true и отдаёт куски ответа по мере поступления."""
        import requests

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if not self.cfg["enable_thinking"]:
            payload["enable_thinking"] = False
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        with requests.post(
            self.url, json=payload, timeout=(5, self.cfg["request_timeout"]), stream=True
        ) as response:
            response.raise_for_status()
            response.encoding = "utf-8"
            for line in response.iter_lines(decode_unicode=True):
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if choices:
                    yield choices[0].get("delta") or {}

    def ask_stream_with_tools(self, text: str, tools: list[dict], executor, on_sentence) -> tuple[str, list[dict]]:
        """Потоковый ответ: предложения озвучиваются по мере генерации."""
        messages = self.history + [{"role": "user", "content": text}]
        actions: list[dict] = []
        answer = ""

        for _ in range(3):
            buffer = ""
            full_text = ""
            calls: dict[int, dict] = {}
            try:
                for delta in self._stream_deltas(messages, tools):
                    piece = delta.get("content") or ""
                    buffer += piece
                    full_text += piece
                    # Озвучиваем законченные предложения, не дожидаясь конца ответа.
                    while True:
                        match = re.match(r"^(.*?[.!?])\s+", buffer)
                        if not match:
                            break
                        sentence = match.group(1).strip()
                        buffer = buffer[match.end() :]
                        if sentence:
                            on_sentence(sentence)

                    for item in delta.get("tool_calls") or []:
                        index = int(item.get("index", 0))
                        call = calls.setdefault(
                            index,
                            {"id": item.get("id", ""), "function": {"name": "", "arguments": ""}},
                        )
                        if item.get("id"):
                            call["id"] = item["id"]
                        function = item.get("function") or {}
                        if function.get("name"):
                            call["function"]["name"] += function["name"]
                        if function.get("arguments"):
                            call["function"]["arguments"] += function["arguments"]
            except Exception as exc:
                log(f"Потоковый ответ не удался ({exc}), использую обычный режим")
                if actions:
                    # Действия уже выполнены — не повторяем их заново.
                    try:
                        message = self._post(messages)
                        answer = self._clean(message.get("content")) or "Готово."
                    except Exception:
                        answer = "Готово."
                    on_sentence(answer)
                    self._remember(text, answer)
                    return answer, actions
                return self.ask_with_tools(text, tools, executor)

            if calls:
                selected = list(calls.values())[:1]
                messages.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": selected,
                    }
                )
                for call in selected:
                    function = call.get("function") or {}
                    name = function.get("name", "")
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        arguments = {}
                    result = executor(name, arguments)
                    actions.append({"name": name, "args": arguments, "result": result})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id") or "call_0",
                            "content": str(result),
                        }
                    )
                # После инструмента отвечаем обычным запросом: повторный stream
                # с сообщением role=tool не поддерживается всеми серверами.
                try:
                    message = self._post(messages)
                    answer = self._clean(message.get("content")) or "Готово."
                except Exception:
                    answer = "Готово."
                on_sentence(answer)
                break

            answer = self._clean(full_text)
            leftover = self._clean(buffer)
            if leftover:
                on_sentence(leftover)
            break

        if not answer:
            answer = "Готово." if actions else ""
        self._remember(text, answer)
        return answer, actions

    def _remember(self, text: str, answer: str) -> None:
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": answer})
        self.history = self.history[:15]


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
            return None
        kwargs = {}
        for key, parameter in (
            ("piper_length_scale", "length_scale"),
            ("piper_noise_scale", "noise_scale"),
            ("piper_noise_w_scale", "noise_w_scale"),
            ("piper_sentence_silence", "sentence_silence"),
        ):
            value = self.cfg.get(key)
            if value is not None:
                kwargs[parameter] = float(value)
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

    def _render(self, text: str, wav_path: str) -> None:
        if self.cfg["piper_exe"]:
            subprocess.run(
                [self.cfg["piper_exe"], "--model", self.cfg["piper_model"], "--output_file", wav_path],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=True,
            )
        elif self.voice is not None:
            with wave.open(wav_path, "wb") as wav_file:
                if hasattr(self.voice, "synthesize_wav"):
                    self.voice.synthesize_wav(text, wav_file, syn_config=self._syn_config())
                else:
                    wav_file.setnchannels(1)
                    wav_file.setsampwidth(2)
                    wav_file.setframerate(self.voice.config.sample_rate)
                    self.voice.synthesize(text, wav_file)
        else:
            raise RuntimeError("Piper не загружен")

    def synthesize_bytes(self, text: str) -> bytes | None:
        """WAV-байты ответа — для отправки по WebSocket на телефон."""
        if not self.cfg["piper_model"]:
            return None
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name
        try:
            self._render(self._with_title(text), wav_path)
            return Path(wav_path).read_bytes()
        except Exception as exc:
            log(f"Ошибка синтеза речи: {exc}")
            return None
        finally:
            Path(wav_path).unlink(missing_ok=True)

    def speak(self, text: str) -> None:
        if not self.cfg["piper_model"]:
            return
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name
        try:
            self._render(self._with_title(text), wav_path)
            self._play(wav_path)
        except Exception as exc:
            log(f"Ошибка синтеза речи: {exc}")
        finally:
            Path(wav_path).unlink(missing_ok=True)

    @staticmethod
    def _play(wav_path: str) -> None:
        import sounddevice as sd
        import soundfile as sf

        data, samplerate = sf.read(wav_path, dtype="float32")
        sd.play(data, samplerate)
        sd.wait()


def record_audio(cfg: Config) -> str:
    """Запись с микрофона: говорим, пока не наступит тишина или не выйдет лимит времени."""
    import numpy as np
    import sounddevice as sd
    import soundfile as sf

    audio_queue: queue.Queue = queue.Queue()

    def callback(indata, frames, time_info, status):
        if status:
            log(f"Предупреждение микрофона: {status}")
        audio_queue.put(indata.copy())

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
                chunk = audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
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
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    sf.write(wav_path, audio, samplerate)
    log(f"Записано {len(audio) / samplerate:.1f} с.")
    return wav_path


def check(cfg: Config) -> None:
    log("=== Проверка окружения ===")
    log(f"Python: {sys.version.split()[0]}")

    for module in ("faster_whisper", "requests", "sounddevice", "soundfile", "numpy", "piper"):
        spec = importlib.util.find_spec(module)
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
            wav_path = record_audio(cfg)
            try:
                text = Transcriber(cfg).transcribe(wav_path)
            finally:
                Path(wav_path).unlink(missing_ok=True)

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
