"""Offline checks for incremental indexing, cache invalidation and ranking."""

import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from mark.data import notes as notes


@pytest.fixture
def offline(tmp_path, monkeypatch):
    folder = tmp_path / "notes"
    folder.mkdir()
    (tmp_path / "config.json").write_text(json.dumps({"notes_dir": str(folder)}), encoding="utf-8")
    monkeypatch.setattr(notes, "ROOT", tmp_path)
    model = Mock()
    model.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    monkeypatch.setattr(notes, "_get_model", lambda name: model)
    yield folder, model
    notes._search_index.cache_clear()


def test_incremental_embeddings_keep_distinct_files(offline, monkeypatch):
    folder, model = offline
    one = folder / "first.md"
    two = folder / "second.txt"
    one.write_text("план", encoding="utf-8")
    two.write_text("план", encoding="utf-8")
    notes.build_index()
    model.embed.assert_called_once_with(["план"])
    assert [row["file"] for row in notes.load_index()] == [str(one), str(two)]
    model.embed.reset_mock()
    with monkeypatch.context() as m:
        save = Mock()
        m.setattr(notes, "save_index", save)
        notes.build_index()
        save.assert_not_called()
    model.embed.assert_not_called()

    two.write_text("новый заказ", encoding="utf-8")
    notes.build_index()
    model.embed.assert_called_once_with(["новый заказ"])
    model.embed.reset_mock()
    two.unlink()
    one.rename(folder / "renamed.md")
    notes.build_index()
    model.embed.assert_not_called()
    assert [row["file"] for row in notes.load_index()] == [str(folder / "renamed.md")]


def test_model_change_rejects_stale_vectors_and_rebuilds(offline):
    folder, model = offline
    (folder / "test.md").write_text("заказ", encoding="utf-8")
    notes.build_index()
    assert "test.md" in notes.search_notes("заказ")
    (folder.parent / "config.json").write_text(
        json.dumps({"notes_dir": str(folder), "notes_model": "different"}), encoding="utf-8"
    )
    model.embed.reset_mock()
    assert "обнови заметки" in notes.search_notes("заказ")
    model.embed.assert_not_called()
    notes.build_index()
    model.embed.assert_called_once_with(["заказ"])
    assert notes.load_index()[0]["model"] == "different"


def test_legacy_search_stable_ties_and_full_text_overlap(offline):
    # The word that wins the token tie lies beyond the 500-char preview.
    notes.save_index([
        {"file": "a", "text": "пусто", "vector": [1, 0]},
        {"file": "b", "text": "х " * 300 + "заказы", "vector": [1, 0]},
        {"file": "c", "text": "другое", "vector": [1, 0]},
    ])
    result = notes.search_notes("заказы", top_k=2)
    assert result.startswith("b (совпадение 1.00)")
    assert "\n\na (совпадение 0.50)" in result
    assert "c (" not in result and "заказы" not in result
    assert "ничего похожего" in notes.search_notes("заказы", top_k=0)


def test_cosine_normalization_threshold_and_zero_vectors(offline):
    notes.save_index([
        {"file": "long", "text": "деталь", "vector": [10, 100]},
        {"file": "short", "text": "другое", "vector": [1, 0]},
    ])
    assert notes.search_notes("тираж", 1) == "short (совпадение 0.50): другое"
    notes.save_index([{"file": "zero", "text": "деталь", "vector": [0, 0]}])
    assert "ничего похожего" in notes.search_notes("тираж")
    assert notes.search_notes("деталь").startswith("zero (совпадение 0.50)")


def test_cache_is_invalidated_on_external_replacement_and_removal(offline, monkeypatch):
    folder, _ = offline
    path = folder.parent / ".mark-data" / "notes_index.json"
    notes.save_index([{"file": "one", "text": "текст", "vector": [1, 0]}])
    reader = Mock(wraps=notes._read_index)
    monkeypatch.setattr(notes, "_read_index", reader)
    assert "one" in notes.search_notes("текст")
    assert "one" in notes.search_notes("иной")
    reader.assert_called_once_with(path)
    replacement = path.with_suffix(".tmp")
    replacement.write_bytes(path.read_bytes().replace(b'"one"', b'"two"'))
    replacement.replace(path)
    assert "two" in notes.search_notes("текст")
    path.unlink()
    assert "обнови заметки" in notes.search_notes("текст")


def test_bad_vectors_do_not_replace_a_good_index(offline):
    folder, model = offline
    note = folder / "old.md"
    note.write_text("старое", encoding="utf-8")
    notes.build_index()
    previous = notes.load_index()
    note.write_text("новое", encoding="utf-8")
    model.embed.side_effect = lambda _: []
    with pytest.raises(ValueError):
        notes.build_index()
    assert notes.load_index() == previous
    before = set(folder.parent.iterdir())
    with pytest.raises(ValueError):
        notes.save_index([{"vector": [float("nan")]}])
    assert notes.load_index() == previous
    assert set(folder.parent.iterdir()) == before


def test_incompatible_vector_size_prompts_for_refresh(offline):
    notes.save_index([{"file": "a", "text": "один", "vector": [1, 2, 3]}])
    assert "обнови заметки" in notes.search_notes("один")


def test_same_second_note_collision_and_failed_refresh(offline, monkeypatch):
    folder, model = offline
    clock = Mock()
    clock.now.return_value = datetime(2026, 1, 1)
    monkeypatch.setattr(notes, "datetime", clock)
    notes.add_note("Идея", "первая")
    model.embed.side_effect = RuntimeError("model unavailable")
    result = notes.add_note("Идея", "вторая")
    assert "сохранена" in result and "не обновлён" in result
    assert sorted(p.read_text(encoding="utf-8") for p in folder.iterdir()) == [
        "# Идея\n\nвторая\n", "# Идея\n\nпервая\n",
    ]


def test_rst_is_consistent_across_preview_and_search(offline):
    folder, _ = offline
    (folder / "example.rst").write_text("план " * 500, encoding="utf-8")
    notes.build_index()
    assert "example.rst" in notes.search_notes("план")
    assert notes.get_note("example.rst") == "example.rst: " + "план " * 300
    assert notes.recent_notes() == "example.rst: " + "план " * 32
