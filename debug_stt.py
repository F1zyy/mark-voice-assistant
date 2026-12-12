"""Отладка распознавания на тестовом WAV."""

from pathlib import Path

from faster_whisper import WhisperModel

root = Path(__file__).resolve().parent
wav = root / "models" / "test_voice.wav"
model = WhisperModel("small", device="cpu", compute_type="int8")

for vad in (False, True):
    print(f"--- vad_filter={vad} ---")
    segments, info = model.transcribe(str(wav), language="ru", vad_filter=vad)
    print("duration:", info.duration, "language:", info.language)
    found = False
    for seg in segments:
        found = True
        print(repr(seg.text), "logprob=", round(seg.avg_logprob, 2), "nospeech=", round(seg.no_speech_prob, 2))
    if not found:
        print("сегментов нет")
