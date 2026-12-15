"""Install pinned model files atomically, or verify them offline with --check."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
BUNDLED = Path("android/MarkPhone/app/src/main/assets/sherpa-stream-ru2")
HF = "https://huggingface.co"
PIPER = f"{HF}/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d/ru/ru_RU/dmitri/medium"
SHERPA = (
    f"{HF}/csukuangfj/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
    "/resolve/31fa603e4f31279c6e1f7600fed13dc4312663ab"
)
CHUNK = 1 << 20


@dataclass(frozen=True)
class Model:
    url: str
    size: int
    sha256: str


# Hugging Face revision, byte count and SHA-256 of the actual file (not an LFS pointer).
FILES = {
    "models/Qwen3-4B-Q4_K_M.gguf": Model(
        f"{HF}/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
        2497280256, "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
    ),
    "models/voices/ru_RU-dmitri-medium.onnx": Model(
        f"{PIPER}/ru_RU-dmitri-medium.onnx",
        63221984, "9ed9941bac7373f2ec1be36627e0e71a349a59ca5522d4363fd50701db05193a",
    ),
    "models/voices/ru_RU-dmitri-medium.onnx.json": Model(
        f"{PIPER}/ru_RU-dmitri-medium.onnx.json",
        6197, "c3741c9c1558fc38e902fd80d39155c32a7d019d7d17e3a43eac66b7bd3fbe09",
    ),
    "models/sherpa-stream-ru2/encoder.int8.onnx": Model(
        f"{SHERPA}/encoder.int8.onnx",
        26214060, "e0db705e94ec35d803b1df4f40cda23d064e1142977c80ab288430b109777a9d",
    ),
    "models/sherpa-stream-ru2/decoder.onnx": Model(
        f"{SHERPA}/decoder.onnx",
        2093080, "89b3088a9e20e1ef7f2e85ce1a3478afe6a9c4ac57369cabcc4beb8e95328ea0",
    ),
    "models/sherpa-stream-ru2/joiner.int8.onnx": Model(
        f"{SHERPA}/joiner.int8.onnx",
        259417, "b55784b071ab7512eab4c7c44e4f5478284ef33c83562cc6a249b972515a31e5",
    ),
    "models/sherpa-stream-ru2/tokens.txt": Model(
        f"{SHERPA}/tokens.txt",
        6388, "93bbbc0bae6b78c0bbb743d4aa9fded3bb5ff3aac5f0200e3a769a5a05e0fdf6",
    ),
    "models/sherpa-stream-ru2/bpe.model": Model(
        f"{SHERPA}/bpe.model",
        246184, "c7a756aeb3550417d6b2ed3efde9a7aa3eea54787d4eac011e9cce6090c9c64a",
    ),
    "models/denoiser/gtcrn_simple.onnx": Model(
        f"{HF}/csukuangfj/speech-enhancement-models/resolve/ccf4b25730940483dbb210d7d251d56e1531d0b4/gtcrn_simple.onnx",
        535638, "e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534",
    ),
}


def verified(path: Path, model: Model) -> bool:
    if not path.is_file() or path.stat().st_size != model.size:
        return False
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() == model.sha256


def install(relative: str, model: Model, *, repair: bool = False) -> None:
    target = ROOT / relative
    if verified(target, model):
        print(f"verified {relative}")
        return
    if target.exists() and not repair:
        raise ValueError(f"{relative}: файл отличается от эталона. Для замены укажите --repair.")
    target.parent.mkdir(parents=True, exist_ok=True)
    bundled = ROOT / BUNDLED / target.name
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as handle:
        partial = Path(handle.name)
    try:
        if relative.startswith("models/sherpa-stream-ru2/") and verified(bundled, model):
            print(f"copy {relative}")
            shutil.copyfile(bundled, partial)
        else:
            print(f"download {relative}")
            with requests.get(model.url, stream=True, timeout=(15, 120)) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    for chunk in response.iter_content(CHUNK):
                        if handle.tell() + len(chunk) > model.size:
                            raise ValueError(f"{relative}: превышен размер файла")
                        handle.write(chunk)
        if not verified(partial, model):
            raise ValueError(f"{relative}: неверный размер или SHA-256")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="проверить файлы без скачивания и записи")
    mode.add_argument("--repair", action="store_true", help="заменить отличающиеся файлы эталонными")
    args = parser.parse_args()
    if args.check:
        invalid = [name for name, model in FILES.items() if not verified(ROOT / name, model)]
        if invalid:
            raise SystemExit("Отсутствуют или повреждены:\n" + "\n".join(invalid))
    else:
        for relative, model in FILES.items():
            try:
                install(relative, model, repair=args.repair)
            except (ValueError, OSError) as exc:
                raise SystemExit(f"{relative}: {exc}") from exc
    print("models ready")


if __name__ == "__main__":
    main()
