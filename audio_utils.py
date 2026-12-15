"""Обработка звука: VAD-обрезка, подавление шума и GTCRN."""

from __future__ import annotations

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
_gtcrn = None


def trim_speech(audio: np.ndarray, sample_rate: int = 16000, pad_ms: int = 200) -> np.ndarray:
    """Оставить только участки с речью (с небольшим запасом по краям)."""
    from faster_whisper.vad import VadOptions, collect_chunks, get_speech_timestamps

    if len(audio) < sample_rate // 10:
        return audio
    options = VadOptions(
        threshold=0.5,
        neg_threshold=0.35,
        min_speech_duration_ms=120,
        min_silence_duration_ms=250,
        speech_pad_ms=pad_ms,
    )
    segments = get_speech_timestamps(audio, vad_options=options, sampling_rate=sample_rate)
    if not segments:
        return audio
    chunks, _ = collect_chunks(audio, segments, sampling_rate=sample_rate)
    if not chunks:
        return audio
    result = np.concatenate(chunks)
    return result.astype("float32")


class NoiseSuppressor:
    """Спектральный шумоподавитель с адаптивным профилем.

    Профиль шума обновляется по участкам, где VAD не слышит речь.
    """

    LEVELS = {
        "light": (1.1, 0.45),
        "normal": (1.3, 0.3),
        "strong": (1.6, 0.15),
    }

    def __init__(
        self,
        sample_rate: int = 16000,
        frame: int = 512,
        hop: int = 256,
        level: str = "light",
    ):
        alpha, floor = self.LEVELS.get(level, self.LEVELS["light"])
        self.frame = frame
        self.hop = hop
        self.alpha = alpha
        self.floor = floor
        self.window = np.hanning(frame).astype("float32")
        self.freqs = np.fft.rfftfreq(frame, 1.0 / sample_rate)
        self.noise: np.ndarray | None = None

    def _spectra(self, audio: np.ndarray):
        if len(audio) < self.frame:
            audio = np.pad(audio, (0, self.frame - len(audio)))
        for start in range(0, len(audio) - self.frame + 1, self.hop):
            segment = audio[start : start + self.frame] * self.window
            yield start, np.fft.rfft(segment)

    def update_noise(self, audio: np.ndarray, silence_mask: np.ndarray | None = None) -> None:
        """Оценить шум по тихим участкам записи."""
        if len(audio) < self.frame * 2:
            return
        mags = []
        rms = []
        for _start, spectrum in self._spectra(audio):
            magnitude = np.abs(spectrum)
            mags.append(magnitude)
            rms.append(float(np.sqrt(np.mean(magnitude**2))))
        mask = silence_mask
        if mask is None and rms:
            threshold = float(np.median(rms)) * 0.7
            mask = [value <= threshold for value in rms]
        selected = [
            magnitude
            for index, magnitude in enumerate(mags)
            if mask is None or index >= len(mask) or mask[index]
        ]
        if not selected:
            return
        profile = np.median(np.stack(selected), axis=0)
        self.noise = profile if self.noise is None else 0.8 * self.noise + 0.2 * profile

    def process(self, audio: np.ndarray) -> np.ndarray:
        if self.noise is None:
            self.update_noise(audio)
        if self.noise is None:
            return audio

        length = len(audio)
        output = np.zeros(length + self.frame, dtype="float32")
        weight = np.zeros(length + self.frame, dtype="float32")

        low_pass = np.ones_like(self.freqs)
        low_pass[self.freqs < 90] = 0.15
        ramp = (self.freqs >= 90) & (self.freqs < 200)
        low_pass[ramp] = 0.15 + 0.85 * (self.freqs[ramp] - 90) / 110

        for start, spectrum in self._spectra(audio):
            magnitude = np.abs(spectrum)
            clean = np.maximum(magnitude - self.alpha * self.noise, self.floor * magnitude)
            gain = clean / (magnitude + 1e-8) * low_pass
            restored = np.fft.irfft(spectrum * gain, n=self.frame)
            output[start : start + self.frame] += restored * self.window
            weight[start : start + self.frame] += self.window**2

        return output[:length] / np.maximum(weight[:length], 1e-6)


class StreamingVAD:
    """Определяет речь в последнем куске аудио."""

    def __init__(self, threshold: float = 0.5, window: int = 512):
        from faster_whisper.vad import get_vad_model

        self.model = get_vad_model()
        self.threshold = threshold
        self.window = window
        self.reset()

    def reset(self) -> None:
        self.buffer = np.zeros(0, dtype="float32")

    def is_speech(self, chunk: np.ndarray) -> bool:
        self.buffer = np.concatenate((self.buffer, chunk))[-3200:]
        usable = len(self.buffer) // self.window * self.window
        if usable < self.window:
            return False
        probabilities = np.asarray(
            self.model(
                self.buffer[:usable], num_samples=self.window, context_size_samples=64
            )
        )
        if probabilities.size == 0:
            return False
        return bool(np.max(probabilities[-2:]) > self.threshold)


def denoise_gtcrn(audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray | None:
    """Нейронное шумоподавление GTCRN через sherpa-onnx."""
    global _gtcrn
    model = ROOT / "models" / "denoiser" / "gtcrn_simple.onnx"
    if not model.exists():
        return None
    try:
        import sherpa_onnx

        if _gtcrn is None:
            config = sherpa_onnx.OfflineSpeechDenoiserConfig()
            config.model.gtcrn.model = str(model)
            config.model.num_threads = 2
            _gtcrn = sherpa_onnx.OfflineSpeechDenoiser(config=config)
        result = _gtcrn.run(np.asarray(audio, dtype="float32"), sample_rate)
        return np.asarray(result.samples, dtype="float32")
    except Exception:
        return None
