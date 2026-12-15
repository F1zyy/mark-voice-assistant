"""Synthetic, offline benchmark for notes.py; no user files or FastEmbed model.

Run this exact script against both revisions from their respective checkout roots:
    python benchmarks/bench_notes.py --count 1000 --runs 25
If a revision predates this benchmark, copy the script to its benchmarks/ first.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if (Path(__file__).resolve().parents[1] / "mark").is_dir():
    from mark.data import notes
else:
    import notes  # baseline checkout


class SyntheticModel:
    """Fixed-cost stand-in. Counts work submitted, not ML inference latency."""

    def __init__(self) -> None:
        self.chunks = 0

    def embed(self, texts):
        self.chunks += len(texts)
        for text in texts:
            seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "little")
            yield np.random.default_rng(seed).standard_normal(384, dtype=np.float32)


def timed_search(query: str, root: Path) -> tuple[float, float, str]:
    before = time.perf_counter_ns()
    cpu = time.process_time_ns()
    response = notes.search_notes(query)
    elapsed_cpu = time.process_time_ns() - cpu
    elapsed = time.perf_counter_ns() - before
    return elapsed / 1e6, elapsed_cpu / 1e6, response.replace(str(root), "<tmp>").replace("\\", "/")


def benchmark(root: Path, count: int, runs: int) -> dict:
    folder = root / "notes"
    folder.mkdir()
    (root / "config.json").write_text(json.dumps({"notes_dir": str(folder)}), encoding="utf-8")
    for n in range(count):
        (folder / f"{n:06}.md").write_text(
            f"Проект код{n} смета для печати образцов. План проверки заказа {n % 23}.",
            encoding="utf-8",
        )
    model = SyntheticModel()
    # Even on older revisions all operations stay inside the temporary root.
    with patch.object(notes, "ROOT", root), patch.object(notes, "_get_model", return_value=model):
        notes.build_index()
        initial = model.chunks
        model.chunks = 0
        notes.build_index()
        unchanged = model.chunks
        model.chunks = 0
        (folder / "new.md").write_text("Дополнительная заявка на тираж", encoding="utf-8")
        notes.build_index()
        added = model.chunks
        first_ms, _, first_answer = timed_search("Дополнительная заявка", root)
        assert "new.md" in first_answer
        digest = hashlib.sha256()
        wall_ms, cpu_ms = [], []
        for n in range(runs):
            target = n * 79 % count
            wall, cpu, answer = timed_search(f"проект код{target} смета", root)
            assert f"{target:06}.md" in answer, answer
            digest.update(answer.encode("utf-8"))
            wall_ms.append(wall)
            cpu_ms.append(cpu)
        # A separate pass: allocation tracing must not inflate timings. Compare
        # retained cold allocations and temporary warm allocations separately.
        if hasattr(notes, "_search_index"):
            notes._search_index.cache_clear()
        tracemalloc.start()
        try:
            timed_search("проект код0 смета", root)
            retained, cold_peak = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            timed_search("проект код1 смета", root)
            warm_peak = tracemalloc.get_traced_memory()[1] - retained
        finally:
            tracemalloc.stop()
    return {
        "python": sys.version.split()[0], "numpy": np.__version__, "chunks": count + 1,
        "embedding_dim": 384, "runs": runs, "answer_sha256": digest.hexdigest(),
        "embedded_initial": initial, "embedded_unchanged": unchanged, "embedded_after_add": added,
        "first_search_ms": round(first_ms, 3),
        "warm_p50_ms": round(statistics.median(wall_ms), 3),
        "warm_p95_ms": round(float(np.percentile(wall_ms, 95)), 3),
        "warm_cpu_p50_ms": round(statistics.median(cpu_ms), 3),
        "cold_retained_bytes": retained, "cold_peak_bytes": cold_peak,
        "warm_temporary_peak_bytes": warm_peak,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--runs", type=int, default=25)
    args = parser.parse_args()
    if args.count < 1 or args.runs < 1:
        parser.error("--count and --runs must both be positive")
    with tempfile.TemporaryDirectory() as folder_name:
        print(json.dumps(benchmark(Path(folder_name), args.count, args.runs), indent=2))
