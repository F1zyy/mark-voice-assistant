"""Скачивание моделей для чистого установщика Марка.

Использование:
    python download_models.py
"""

from __future__ import annotations

from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
HF = "https://huggingface.co"
CHUNK = 1 << 20

FILES = {
    "models/Qwen3-4B-Q4_K_M.gguf": (
        f"{HF}/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf"
    ),
    "models/voices/ru_RU-dmitri-medium.onnx": (
        f"{HF}/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx"
    ),
    "models/voices/ru_RU-dmitri-medium.onnx.json": (
        f"{HF}/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx.json"
    ),
    "models/sherpa-stream-ru2/encoder.int8.onnx": (
        f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/resolve/main/encoder.int8.onnx"
    ),
    "models/sherpa-stream-ru2/decoder.onnx": (
        f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/resolve/main/decoder.onnx"
    ),
    "models/sherpa-stream-ru2/joiner.int8.onnx": (
        f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/resolve/main/joiner.int8.onnx"
    ),
    "models/sherpa-stream-ru2/tokens.txt": (
        f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/resolve/main/tokens.txt"
    ),
    "models/sherpa-stream-ru2/bpe.model": (
        f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/resolve/main/bpe.model"
    ),
    "models/denoiser/gtcrn_simple.onnx": (
        f"{HF}/csukuangfj/speech-enhancement-models/resolve/main/gtcrn_simple.onnx"
    ),
}


def main() -> None:
    for relative, url in FILES.items():
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size > 0:
            print(f"skip {relative}")
            continue
        print(f"download {relative}")
        with requests.get(url, stream=True, timeout=120) as response:
            response.raise_for_status()
            with target.open("wb") as handle:
                for chunk in response.iter_content(CHUNK):
                    if chunk:
                        handle.write(chunk)
    print("models ready")


if __name__ == "__main__":
    main()
