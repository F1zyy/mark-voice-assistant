"""Локальная память Марка: поиск по заметкам без интернета."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

import numpy as np

from mark.paths import ROOT, local_file
_DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
_WRITE_LOCK = RLock()
_FILE_TYPES = (".md", ".txt", ".rst")


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


@lru_cache(maxsize=1)
def _get_model(name: str):
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=name)


def _notes_dir() -> Path:
    path = Path(_cfg().get("notes_dir", str(Path.home() / "Documents" / "MarkNotes")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path(config: dict | None = None) -> Path:
    if config is None:
        config = _cfg()
    return local_file(config.get("notes_index", "notes_index.json"), root=ROOT, create=False)


def _read_index(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) and all(isinstance(row, dict) for row in data) else []


def load_index() -> list[dict]:
    return _read_index(_index_path())


def save_index(data: list[dict]) -> None:
    """Replace only a complete index; never truncate the live file on failure."""
    path = _index_path()
    with _WRITE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        output = NamedTemporaryFile(
            "w", dir=path.parent, prefix=".notes-index-", suffix=".tmp",
            encoding="utf-8", delete=False,
        )
        temporary = Path(output.name)
        try:
            with output:
                output.write("[")
                for i, row in enumerate(data):
                    if i:
                        output.write(",")
                    output.write(json.dumps(row, ensure_ascii=False, allow_nan=False))
                output.write("]")
            temporary.replace(path)
            _search_index.cache_clear()
        finally:
            temporary.unlink(missing_ok=True)


def _chunks(text: str, size: int = 500, overlap: int = 80) -> list[str]:
    words = text.split()
    if not words:
        return []
    result = []
    step = size - overlap
    for start in range(0, len(words), step):
        piece = " ".join(words[start : start + size])
        if piece:
            result.append(piece)
        if start + size >= len(words):
            break
    return result


def _embed(texts: list[str], model: str) -> np.ndarray:
    vectors = np.asarray(list(_get_model(model).embed(texts)), dtype="float32")
    if (
        vectors.ndim != 2 or vectors.shape[0] != len(texts)
        or not vectors.shape[1] or not np.isfinite(vectors).all()
    ):
        raise ValueError("Некорректные векторы заметок")
    return vectors


def _note_files():
    return (p for p in _notes_dir().rglob("*") if p.is_file() and p.suffix.lower() in _FILE_TYPES)


def _reusable(rows: list[dict], model: str) -> dict[str, list]:
    """Legacy rows remain searchable but have no model provenance for reuse."""
    cache = {}
    width = None
    for row in rows:
        if row.get("model") != model or not isinstance(row.get("text"), str):
            continue
        try:
            vector = np.asarray(row.get("vector"), dtype="float32")
        except (ValueError, TypeError, OverflowError):
            continue
        if vector.ndim != 1 or not vector.size or not np.isfinite(vector).all():
            continue
        if width is not None and vector.size != width:
            return {}
        width = vector.size
        cache[row["text"]] = row["vector"]
    return cache


def build_index() -> str:
    with _WRITE_LOCK:
        model = _cfg().get("notes_model", _DEFAULT_MODEL)
        files = sorted(_note_files())
        rows = []
        for path in files:
            content = path.read_text(encoding="utf-8", errors="ignore")
            for piece in _chunks(content):
                rows.append({"file": str(path), "text": piece, "model": model})

        old = load_index()
        cache = _reusable(old, model)
        texts = dict.fromkeys(row["text"] for row in rows)
        missing = [text for text in texts if text not in cache]
        if missing:
            added = _embed(missing, model)
            if cache and added.shape[1] != len(next(iter(cache.values()))):
                # An incompatible model was installed under the same name.
                missing = list(texts)
                added = _embed(missing, model)
            cache.update(zip(missing, added.tolist()))
        for row in rows:
            row["vector"] = cache[row["text"]]
        if not rows or rows != old:
            save_index(rows)
        return f"Проиндексировано {len(rows)} кусков из {len(files)} заметок"


def _stem(word: str) -> str:
    endings = ("иями", "ями", "ами", "ией", "иях", "ах", "ях", "ов", "ев", "ий", "ый", "ая", "ое", "ые", "ия", "ья", "ью", "ей", "ой", "ем", "ом", "им", "ым", "их", "ых", "у", "ю", "а", "я", "е", "и", "ь")
    for ending in endings:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _tokens(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-zа-яё0-9]+", text.lower())}


@dataclass(frozen=True, slots=True)
class _SearchIndex:
    entries: list[tuple[str, str]]
    matrix: np.ndarray
    norms: np.ndarray
    postings: dict[str, np.ndarray]


@lru_cache(maxsize=1)
def _search_index(path: Path, model: str, stamp: tuple) -> _SearchIndex | None:
    """Cache one compact snapshot, not the JSON's lists of Python floats."""
    rows = _read_index(path)
    if not rows:
        return None
    entries = []
    hits: dict[str, list[int]] = {}
    for i, row in enumerate(rows):
        if (
            row.get("model", model) != model or not isinstance(row.get("text"), str)
            or not isinstance(row.get("file"), str)
        ):
            return None
        entries.append((row["file"], row["text"][:500]))
        for term in _tokens(row["text"]):
            hits.setdefault(term, []).append(i)
    try:
        matrix = np.asarray([row.get("vector") for row in rows], dtype="float32")
    except (ValueError, TypeError, OverflowError):
        return None
    if matrix.ndim != 2 or not matrix.shape[1] or not np.isfinite(matrix).all():
        return None
    postings = {term: np.asarray(ids, dtype=np.intp) for term, ids in hits.items()}
    return _SearchIndex(entries, matrix, np.linalg.norm(matrix, axis=1), postings)


def search_notes(query: str, top_k: int = 3) -> str:
    refresh = "Заметки ещё не проиндексированы. Скажите «Марк, обнови заметки»."
    config = _cfg()
    path = _index_path(config)
    try:
        stat = path.stat()
    except OSError:
        _search_index.cache_clear()
        return refresh
    model = config.get("notes_model", _DEFAULT_MODEL)
    stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    index = _search_index(path, model, stamp)
    if index is None:
        return refresh
    vector = _embed([query], model)[0]
    if vector.size != index.matrix.shape[1]:
        return refresh

    # Same 50/50 cosine and token overlap. Avoid launching a threaded BLAS
    # team for a single matrix-vector product on each voice request.
    dots = np.einsum("ij,j->i", index.matrix, vector)
    semantic = dots / (np.linalg.norm(vector) * index.norms + 1e-8)
    terms = _tokens(query)
    overlap = np.zeros(len(index.entries))
    for term in terms:
        if term in index.postings:
            overlap[index.postings[term]] += 1
    scores = (semantic + overlap / (len(terms) + 1e-8)) * 0.5
    best = np.argsort(-scores, kind="stable")[:max(0, top_k)]
    if not best.size or scores[best[0]] < 0.12:
        return "В заметках ничего похожего не нашёл."
    parts = []
    for i in best:
        file, snippet = index.entries[i]
        parts.append(f"{file} (совпадение {scores[i]:.2f}): {snippet}")
    return "\n\n".join(parts)


def add_note(title: str, text: str) -> str:
    name = re.sub(r"[^\w\- ]+", "", title.strip() or "Заметка").strip().replace(" ", "_")
    with _WRITE_LOCK:
        folder = _notes_dir()
        base = f"{name}_{datetime.now():%Y%m%d_%H%M%S}"
        i = 0
        while True:
            path = folder / (f"{base}_{i}.md" if i else f"{base}.md")
            try:
                with path.open("x", encoding="utf-8") as output:
                    output.write(f"# {title}\n\n{text}\n")
                break
            except FileExistsError:
                i += 1
        try:
            build_index()
        except Exception:
            return f"Заметка сохранена: {path}. Индекс не обновлён, попробуйте «обнови заметки»."
        return f"Заметка сохранена: {path}"


def _preview(path: Path, limit: int) -> str:
    with path.open(encoding="utf-8", errors="ignore") as stream:
        return stream.read(limit)


def recent_notes(limit: int = 5) -> str:
    files = sorted(
        _note_files(),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    if not files:
        return "Заметок пока нет."
    return "\n".join(f"{p.name}: {_preview(p, 160)}" for p in files)


def get_note(name: str) -> str:
    from rapidfuzz import fuzz, process

    files = list(_note_files())
    if not files:
        return "Заметок пока нет."
    match = process.extractOne(name, [p.name for p in files], scorer=fuzz.WRatio, score_cutoff=55)
    if not match:
        return f"Не нашёл заметку «{name}»."
    path = files[match[2]]
    return f"{path.name}: {_preview(path, 1500)}"
