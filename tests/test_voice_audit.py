"""Offline audio regressions: no device, ONNX model, server, or Windows process."""
from __future__ import annotations

import io
import sys
import threading
import wave
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from mark import core as core
from mark.desktop import daemon as daemon
from mark.audio import capture as voice


def frame(value=0.0):
    return np.full(voice.BLOCK, value, dtype="float32")


@pytest.fixture
def listener(monkeypatch):
    vad = Mock()
    vad.is_speech.side_effect = lambda samples: samples[0] > 0.1
    monkeypatch.setattr(voice, "StreamingVAD", lambda _: vad)
    wake = Mock()
    wake.feed.return_value = "Марк"
    mic = voice.Listener(dict(core.DEFAULT_CONFIG, wake_silence=0.25), wake)
    monkeypatch.setattr(daemon, "listener", mic)
    yield mic
    mic.close()


def test_wake_requires_whole_word():
    match = voice.wake_pattern("Марк").search
    assert match("Эй, МАРК! Открой")
    assert not match("ярмарка")
    assert not match("маркетинг")
    with pytest.raises(ValueError):
        voice.wake_pattern(" ")


def test_wake_stream_uses_numpy_and_resets_at_endpoint():
    wake = voice.WakeStream.__new__(voice.WakeStream)
    wake.recognizer = recognizer = Mock()
    wake.stream = stream = Mock()
    recognizer.is_ready.side_effect = (True, False)
    recognizer.get_result.return_value = "Марк"
    recognizer.is_endpoint.return_value = True
    block = frame()
    assert wake.feed(block) == "Марк"
    args = stream.accept_waveform.call_args.args
    assert args[0] == 16000 and args[1] is block
    assert wake.stream is recognizer.create_stream.return_value


def test_pre_roll_contains_trigger_once_and_waits_for_speech(listener):
    listener.wake.feed.side_effect = ("маркет", "Марк")
    for now, intensity in ((0, 0.03), (0.1, 0.04), (1.2, 0), (1.3, 0.5), (1.5, 0)):
        listener.feed(frame(intensity), now)
    assert listener.queue.empty()
    listener.feed(frame(), 1.6)
    _, audio = listener.queue.get_nowait()
    assert audio.size == voice.BLOCK * 6
    np.testing.assert_allclose(audio[::voice.BLOCK], [0.03, 0.04, 0, 0.5, 0, 0])
    listener.vad.reset.assert_called_once()
    listener.finish()
    assert not listener.busy


def test_callback_copies_portaudio_memory_and_does_not_run_models(listener):
    data = frame(0.5)[:, None]
    listener.callback(data, len(data), None, None)
    data[:] = 0
    listener.wake.feed.assert_not_called()
    listener.worker.start()
    listener.frames.join()
    assert listener.capture[0][0] == 0.5
    listener.set_paused(True)
    listener.callback(data, len(data), None, None)
    listener.wake.feed.return_value = ""
    listener.set_paused(False)
    listener.callback(data, len(data), None, None)
    listener.frames.join()
    assert listener.capture is None
    assert len(listener.history) == 1
    listener.close()
    assert not listener.worker.is_alive()


def test_overrun_never_combines_audio_across_gap(listener):
    block = frame()[:, None]
    for _ in range(listener.frames.maxsize + 1):
        listener.callback(block, len(block), None, None)
    assert listener.dropped == 1
    listener.worker.start()
    listener.frames.join()
    listener.wake.feed.assert_not_called()
    assert listener.queue.empty()
    listener.callback(block, len(block), None, True)
    assert listener.dropped == 2


def test_pause_during_recognition_discards_command(listener, monkeypatch):
    listener.feed(frame(), 1)
    listener.feed(frame(0.3), 2)
    listener.feed(frame(), 3)
    assert listener.busy
    dispatch = Mock()
    monkeypatch.setattr(daemon, "handle_text", dispatch)

    def decode(audio):
        assert audio.dtype == np.float32
        listener.set_paused(True)
        listener.set_paused(False)
        return "Марк, закрой приложение"

    daemon.process_command(listener.cfg, SimpleNamespace(transcribe=decode), None, None)
    dispatch.assert_not_called()
    assert not listener.busy


def test_failed_stream_releases_speech_worker_and_mutes_microphone(listener, monkeypatch):
    output = []

    def speak(sentence):
        output.append((sentence, listener.speaking))
        listener.callback(frame()[:, None], voice.BLOCK, None, None)

    def stream(text, tools, executor, on_sentence):
        on_sentence("Раз.")
        on_sentence("Два.")
        raise ValueError("stream failed")

    monkeypatch.setattr(daemon, "parse_intent", lambda *args: None)
    with pytest.raises(ValueError, match="stream failed"):
        daemon.handle_text(listener.cfg, SimpleNamespace(ask_stream_with_tools=stream),
                           SimpleNamespace(speak=speak), "Марк, привет")
    assert output == [("Раз.", True), ("Два.", True)]
    assert not listener.speaking and listener.frames.empty()
    assert not any(t.name == "mark-speech" for t in threading.enumerate())


def test_piper_fallback_in_memory_wav_and_config(monkeypatch, tmp_path):
    model = tmp_path / "fake.onnx"
    model.touch()
    cfg = dict(core.DEFAULT_CONFIG, piper_model=str(model))
    voice_model = Mock()

    def synthesize(text, wav, syn_config):
        assert text == "Привет, сэр."
        assert syn_config == (1.05, 0.5, 0.6)
        wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * 100)

    voice_model.synthesize_wav.side_effect = synthesize
    factory = Mock()
    factory.load.return_value = voice_model
    monkeypatch.setitem(sys.modules, "piper_tts", None)
    monkeypatch.setitem(sys.modules, "piper_tts.config", None)
    monkeypatch.setitem(sys.modules, "piper", SimpleNamespace(PiperVoice=factory, __file__="piper.py"))

    def legacy(length_scale, noise_scale, noise_w_scale):
        return length_scale, noise_scale, noise_w_scale

    monkeypatch.setitem(sys.modules, "piper.config", SimpleNamespace(SynthesisConfig=legacy))
    speaker = core.Speaker(cfg)
    monkeypatch.setattr(core.tempfile, "NamedTemporaryFile", lambda *a, **k: pytest.fail("disk WAV"))
    data = speaker.synthesize_bytes("Привет.")
    with wave.open(io.BytesIO(data), "rb") as wav:
        assert wav.getframerate() == 22050
        assert wav.getnframes() == 100
    play = Mock()
    monkeypatch.setattr(speaker, "_play", play)
    speaker.speak("Привет.")
    assert play.call_args.args[0].getvalue() == data


def test_simulate_stereo_resamples_without_wall_clock_or_devices(listener, monkeypatch, tmp_path):
    path = tmp_path / "input.wav"
    sf.write(path, np.column_stack((np.ones(2400), np.zeros(2400))), 8000, subtype="FLOAT")
    transcriber = Mock()
    transcriber.transcribe.return_value = "Марк, привет"
    dispatch = Mock()
    monkeypatch.setattr(daemon, "WakeStream", lambda cfg: listener.wake)
    monkeypatch.setattr(daemon, "Brain", Mock())
    monkeypatch.setattr(daemon, "Speaker", Mock())
    monkeypatch.setattr(daemon, "Transcriber", lambda cfg: transcriber)
    monkeypatch.setattr(daemon, "handle_text", dispatch)
    monkeypatch.setattr(daemon.time, "sleep", lambda _: pytest.fail("wall-clock playback"))
    daemon.simulate(listener.cfg, path)
    dispatch.assert_called_once()
    audio = transcriber.transcribe.call_args.args[0]
    assert audio.ndim == 1 and audio.dtype == np.float32
    assert np.count_nonzero(audio) == 4800
    np.testing.assert_allclose(audio[:4800], 0.5)


def test_desktop_fast_path_uses_parser_arguments_without_asking_model(listener, monkeypatch):
    action = Mock(return_value={"name": "open_app", "args": {"app": "Калькулятор"}, "result": "Открываю"})
    monkeypatch.setattr(daemon, "_run_action", action)
    monkeypatch.setattr(daemon, "parse_intent", lambda *_: ("open_app", {"app": "Калькулятор"}))
    model = Mock()
    speaker = Mock()
    daemon.handle_text(listener.cfg, model, speaker, "Марк, открой калькулятор")
    model.ask_with_tools.assert_not_called()
    model.ask_stream_with_tools.assert_not_called()
    assert action.call_args.args[1:] == ("open_app", {"app": "Калькулятор"})
    speaker.speak.assert_called_once_with("Открываю")


def test_model_cannot_run_desktop_mutation(listener, monkeypatch):
    action = Mock()
    monkeypatch.setattr(daemon, "_run_action", action)
    monkeypatch.setattr(daemon, "parse_intent", lambda *_: None)

    def fake_model(text, tools, executor, _on_sentence):
        assert tools == []
        assert executor("close_app", {"app": "Калькулятор"}).startswith("Отклонено")
        return "Не выполняю действие.", []

    daemon.handle_text(listener.cfg, SimpleNamespace(ask_stream_with_tools=fake_model),
                       Mock(), "Марк, я не хочу закрыть калькулятор")
    action.assert_not_called()


def test_desktop_startup_failure_terminates_only_owned_model(monkeypatch):
    from mark.desktop import instance as desktop_instance
    monkeypatch.setattr(daemon.sys, "argv", ["mark.desktop.daemon.py"])
    monkeypatch.setattr(daemon.Config, "load", lambda: dict(core.DEFAULT_CONFIG))
    monkeypatch.setattr(daemon, "setup_logging", lambda *_: None)
    monkeypatch.setattr(daemon, "stop_event", threading.Event())
    monkeypatch.setattr(daemon, "listener", None)
    monkeypatch.setattr(desktop_instance, "start_instance", lambda *_: True)
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(daemon, "ensure_server", lambda *_: child)
    monkeypatch.setattr(daemon, "WakeStream", Mock(side_effect=RuntimeError("wake error")))
    with pytest.raises(RuntimeError, match="wake error"):
        daemon.main()
    child.terminate.assert_called_once_with()
