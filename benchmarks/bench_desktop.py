"""Measure exact app-index lookup, not voice/OS latency. No real desktop access.

Run from each revision with this file in its benchmarks directory:
    python benchmarks/bench_desktop.py --count 1000 --runs 200
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if (Path(__file__).resolve().parents[1] / "mark").is_dir():
    from mark.desktop import skills
else:
    import skills  # baseline checkout


def measure(root: Path, count: int, runs: int) -> dict:
    # Works unchanged on the original skills.py and after the resolver extraction.
    resolver = sys.modules[skills.resolve_app.__module__]
    resolver.ROOT = root
    (root / "config.json").write_text('{"app_index": "app_index.json"}', encoding="utf-8")
    apps = [{"name": f"studio {i:05d}", "target": f"tool{i}.exe", "args": ""} for i in range(count)]
    (root / "app_index.json").write_text(json.dumps(apps, indent=2), encoding="utf-8")

    def lookup(i):
        start = time.perf_counter_ns()
        result = skills.resolve_app(apps[i]["name"])
        elapsed = (time.perf_counter_ns() - start) / 1000
        assert result == apps[i], (result, apps[i])
        return elapsed

    cold_us = lookup(count - 1)
    warm_us = [lookup(i * 37 % count) for i in range(runs)]
    # Count allocations separately to avoid inflating timings.
    tracemalloc.start()
    try:
        lookup(count - 1)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return {
        "python": sys.version.split()[0], "apps": count, "runs": runs,
        "cold_us": round(cold_us, 2), "warm_median_us": round(statistics.median(warm_us), 2),
        "warm_p95_us": round(sorted(warm_us)[(95 * runs - 1) // 100], 2),
        "warm_peak_temp_bytes": peak,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--runs", type=int, default=200)
    args = parser.parse_args()
    if args.count < 1 or args.runs < 1:
        parser.error("count and runs must be positive")
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(measure(Path(tmp), args.count, args.runs), indent=2))
