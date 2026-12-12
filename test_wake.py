"""Проверка потокового распознавания: ищет слово «Марк» в WAV."""

from pathlib import Path

import numpy as np
import sherpa_onnx
import soundfile as sf

root = Path(__file__).resolve().parent
base = root / "models" / "sherpa-stream-ru2"

recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
    tokens=str(base / "tokens.txt"),
    encoder=str(base / "encoder.int8.onnx"),
    decoder=str(base / "decoder.onnx"),
    joiner=str(base / "joiner.int8.onnx"),
    bpe_vocab=str(base / "bpe.model"),
    modeling_unit="bpe",
    num_threads=2,
    sample_rate=16000,
    decoding_method="greedy_search",
)

wav = root / "models" / "test_voice.wav"
data, sr = sf.read(str(wav), dtype="float32")
if sr != 16000:
    n = int(len(data) * 16000 / sr)
    data = np.interp(np.linspace(0, len(data), n), np.arange(len(data)), data).astype("float32")

stream = recognizer.create_stream()
for offset in range(0, len(data), 1600):
    stream.accept_waveform(16000, data[offset : offset + 1600].tolist())
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    text = recognizer.get_result(stream)
    if text:
        print(repr(text))

final = recognizer.get_result(stream).lower()
print("ИТОГО:", repr(final), "| Марк найден:", "марк" in final)
