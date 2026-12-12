"""Локальная память Марка: поиск по заметкам без интернета."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
_embedding_model = None


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _get_model():
    global _embedding_model
    if _embedding_model is None:
        from fastembed import TextEmbedding

        _embedding_model = TextEmbedding(
            model_name=_cfg().get(
                "notes_model", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
            )
        )
    return _embedding_model


def _notes_dir() -> Path:
    path = Path(_cfg().get("notes_dir", str(Path.home() / "Documents" / "MarkNotes")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path() -> Path:
    return ROOT / _cfg().get("notes_index", "notes_index.json")


def load_index() -> list[dict]:
    try:
        return json.loads(_index_path().read_text(encoding="utf-8"))
    except Exception:
        return []


def save_index(data: list[dict]) -> None:
    _index_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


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


def _embed(texts: list[str]) -> np.ndarray:
    vectors = list(_get_model().embed(texts))
    return np.asarray(vectors, dtype="float32")


def build_index() -> str:
    entries: list[dict] = []
    files = sorted(
        path for path in _notes_dir().rglob("*")
        if path.is_file() and path.suffix.lower() in (".md", ".txt", ".rst")
    )
    texts: list[str] = []
    metas: list[dict] = []
    for path in files:
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for piece in _chunks(content):
            texts.append(piece)
            metas.append({"file": str(path), "text": piece})

    if texts:
        vectors = _embed(texts)
        for meta, vector in zip(metas, vectors):
            meta["vector"] = vector.tolist()
            entries.append(meta)
    save_index(entries)
    return f"Проиндексировано {len(entries)} кусков из {len(files)} заметок"


def _stem(word: str) -> str:
    endings = ("иями", "ями", "ами", "ией", "иях", "ах", "ях", "ов", "ев", "ий", "ый", "ая", "ое", "ые", "ия", "ья", "ью", "ей", "ой", "ем", "ом", "им", "ым", "их", "ых", "у", "ю", "а", "я", "е", "и", "ь")
    for ending in endings:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _tokens(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-zа-яё0-9]+", text.lower())}


def search_notes(query: str, top_k: int = 3) -> str:
    index = load_index()
    if not index:
        return "Заметки ещё не проиндексированы. Скажите «Марк, обнови заметки»."
    query_vector = _embed([query])[0]
    query_tokens = _tokens(query)
    scored = []
    for item in index:
        vector = np.asarray(item.get("vector", []), dtype="float32")
        if vector.size == 0:
            continue
        norm = np.linalg.norm(vector)
        semantic = float(np.dot(query_vector, vector) / (np.linalg.norm(query_vector) * norm + 1e-8))
        item_tokens = _tokens(item.get("text", ""))
        overlap = len(query_tokens & item_tokens) / (len(query_tokens) + 1e-8)
        scored.append((0.5 * semantic + 0.5 * overlap, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    best = scored[:top_k]
    if not best or best[0][0] < 0.12:
        return "В заметках ничего похожего не нашёл."
    parts = []
    for score, item in best:
        parts.append(f"{item['file']} (совпадение {score:.2f}): {item['text'][:500]}")
    return "\n\n".join(parts)


def add_note(title: str, text: str) -> str:
    name = re.sub(r"[^\w\- ]+", "", title.strip() or "Заметка").strip().replace(" ", "_")
    path = _notes_dir() / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.md"
    path.write_text(f"# {title}\n\n{text}\n", encoding="utf-8")
    build_index()
    return f"Заметка сохранена: {path}"


def recent_notes(limit: int = 5) -> str:
    files = sorted(
        (p for p in _notes_dir().rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    if not files:
        return "Заметок пока нет."
    return "\n".join(f"{p.name}: {p.read_text(encoding='utf-8', errors='ignore')[:160]}" for p in files)


def get_note(name: str) -> str:
    from rapidfuzz import fuzz, process

    files = [p for p in _notes_dir().rglob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt")]
    if not files:
        return "Заметок пока нет."
    match = process.extractOne(name, [p.name for p in files], scorer=fuzz.WRatio, score_cutoff=55)
    if not match:
        return f"Не нашёл заметку «{name}»."
    path = next(p for p in files if p.name == match[0])
    return f"{path.name}: {path.read_text(encoding='utf-8', errors='ignore')[:1500]}"
