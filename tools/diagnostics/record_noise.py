"""Записать 10 секунд шума вашей комнаты: python record_noise.py [секунд]."""


def main() -> None:
    import sys
    import wave
    from pathlib import Path

    import numpy as np
    import sounddevice as sd

    from mark.paths import ROOT, diagnostic_file
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
    print(f"Записываю {seconds:.0f} с фонового шума. Не говорите в это время...")

    audio = sd.rec(
        int(seconds * 16000), samplerate=16000, channels=1, dtype="float32"
    )
    sd.wait()
    out = diagnostic_file("noise_sample.wav", output=True)
    with wave.open(str(out), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes((np.clip(audio[:, 0], -1, 1) * 32767).astype("<i2").tobytes())
    print(f"Сохранено: {out}")


if __name__ == "__main__":
    main()
