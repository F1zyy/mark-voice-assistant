"""Offline PCM transport microbenchmark (no inference, hardware or network).

Copy this script into benchmarks/ on each revision and run from its repo root:
    python benchmarks/bench_voice.py

The old consumer decodes its temporary WAV with soundfile as a proxy for
Whisper's decoder. Neither time includes Whisper, VAD, LLM or playback.
Run each revision in its own process: baseline SpeechQueue workers leak.
"""

from __future__ import annotations

import json
import statistics
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def benchmark():
    sys.modules.setdefault("sounddevice", SimpleNamespace())
    if (Path(__file__).resolve().parents[1] / "mark").is_dir():
        from mark.desktop import daemon
        from mark.core import DEFAULT_CONFIG
    else:
        import mark_daemon as daemon  # baseline checkout
        from jarvis_core import DEFAULT_CONFIG

    rng = np.random.default_rng(42)
    pcm = rng.integers(-32768, 32768, size=48000, dtype=np.int16).astype("float32") / 32768
    received = None
    disk_reads = 0

    def consume(source):
        nonlocal received, disk_reads
        if isinstance(source, str):
            received, _ = sf.read(source, dtype="float32")
            disk_reads += 1
        else:
            received = source
        return "ok"

    with patch(daemon.Listener.__module__ + ".StreamingVAD", lambda _: None):
        mic = daemon.Listener(DEFAULT_CONFIG, None)
    transcriber = SimpleNamespace(transcribe=consume)
    elapsed = []
    with patch.object(daemon, "listener", mic), patch.object(daemon, "handle_text", lambda *args: None):
        for i in range(105):
            received = None
            mic.busy = True
            mic.queue.put((mic.generation, pcm) if hasattr(mic, "generation") else pcm)
            started = time.perf_counter_ns()
            daemon.process_command(DEFAULT_CONFIG, transcriber, None, None)
            duration = time.perf_counter_ns() - started
            np.testing.assert_array_equal(received, pcm)
            if i >= 5:
                elapsed.append(duration / 1000)
            else:
                disk_reads = 0

    spoken = []
    speaker = SimpleNamespace(speak=spoken.append)
    baseline = set(threading.enumerate())
    for i in range(20):
        queue = daemon.SpeechQueue(speaker)
        queue.put(str(i))
        queue.drain()
    assert spoken == [str(i) for i in range(20)]
    return {
        "runs": len(elapsed),
        "seconds_pcm": len(pcm) / 16000,
        "temp_wav_reads": disk_reads,
        "transport_p50_us": round(statistics.median(elapsed), 2),
        "transport_p95_us": round(float(np.percentile(elapsed, 95)), 2),
        "live_workers_after_20_replies": len(set(threading.enumerate()) - baseline),
    }


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
