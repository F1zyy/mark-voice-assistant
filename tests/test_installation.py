"""Model installation and manual diagnostics without hardware or network access."""

import asyncio
import hashlib
import json
import subprocess
import sys
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.setup import download_models as models
from tools.diagnostics import probe as probe


def test_manual_diagnostics_are_import_safe_without_site_packages():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable, "-I", "-B", "-S", "-c",
            "import importlib, pathlib, sys; sys.path.insert(0, str(pathlib.Path.cwd())); "
            "[importlib.import_module('tools.diagnostics.' + file.stem) "
            "for file in pathlib.Path('tools/diagnostics').glob('*.py') if not file.name.startswith('_')]",
        ],
        cwd=root, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout and not result.stderr


def test_live_probe_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["tools.diagnostics.server_client.py"])
    with pytest.raises(SystemExit) as exc:
        probe.run(probe.text_messages("тест"))
    assert exc.value.code == 2


def test_probe_credentials_are_separate_and_never_part_of_the_url(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    local, remote = "L" * 30, "R" * 30
    (tmp_path / "config.json").write_text(json.dumps({
        "server_host": "0.0.0.0", "server_port": 9000, "server_token": local,
    }), encoding="utf-8")
    url, options = probe.connection_options(False)
    assert url == "ws://127.0.0.1:9000/"
    assert options["additional_headers"]["Authorization"] == f"Bearer {local}"
    monkeypatch.setenv("MARK_TEST_URL", "wss://server.invalid/")
    monkeypatch.delenv("MARK_TEST_TOKEN", raising=False)
    with pytest.raises(ValueError):
        probe.connection_options(True)
    monkeypatch.setenv("MARK_TEST_TOKEN", remote)
    url, options = probe.connection_options(True)
    assert url == "wss://server.invalid/"
    assert options["additional_headers"]["Authorization"] == f"Bearer {remote}"
    assert options["host"] == "server.invalid" and options["proxy"] is None


def test_remote_probe_skips_local_app_inventory(monkeypatch, tmp_path):
    import websockets

    monkeypatch.setattr(probe, "ROOT", tmp_path)
    (tmp_path / "phone_apps.txt").write_text("Example | local.package", encoding="utf-8")
    monkeypatch.setenv("MARK_TEST_URL", "wss://server.invalid/")
    monkeypatch.setenv("MARK_TEST_TOKEN", "R" * 30)
    sent = []

    async def send(payload):
        sent.append(json.loads(payload))

    async def recv():
        return '{"type":"done"}'

    @asynccontextmanager
    async def connect(url, **options):
        yield SimpleNamespace(send=send, recv=recv)

    monkeypatch.setattr(websockets, "connect", connect)
    messages = probe.text_messages("тест")
    asyncio.run(probe._probe(messages, remote=True))
    assert sent == messages


@pytest.mark.parametrize("url", ["ws://server.invalid/", "wss://server.invalid/?token=x", "wss://u:p@server.invalid/"])
def test_remote_probe_forbids_cleartext_and_url_credentials(url, monkeypatch):
    monkeypatch.setenv("MARK_TEST_URL", url)
    monkeypatch.setenv("MARK_TEST_TOKEN", "X" * 30)
    with pytest.raises(ValueError):
        probe.connection_options(True)


def test_audio_probe_uses_mono_16khz_pcm(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf

    monkeypatch.setattr(probe, "ROOT", tmp_path)
    (tmp_path / "models").mkdir()
    sf.write(tmp_path / "models/test_voice.wav", np.tile([0.75, -0.25], (800, 1)), 8000)
    pcm = np.frombuffer(probe._pcm(), dtype="<i2")
    assert len(pcm) == 1600
    assert np.allclose(pcm, 8192, atol=1)


def test_bundled_wake_models_match_the_pinned_release_and_install_offline(tmp_path, monkeypatch):
    assets = models.ROOT / models.BUNDLED
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.setattr(models, "BUNDLED", assets)
    monkeypatch.setattr(models.requests, "get", lambda *a, **k: pytest.fail("unexpected download"))
    wake = {name: m for name, m in models.FILES.items() if "/sherpa-stream-ru2/" in name}
    assert len(wake) == 5
    for name, model in wake.items():
        models.install(name, model)
        target = tmp_path / name
        assert models.verified(target, model)
        before = target.stat().st_mtime_ns
        models.install(name, model)
        assert target.stat().st_mtime_ns == before


def test_check_only_reports_all_missing_files_without_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.setattr(models.requests, "get", lambda *a, **k: pytest.fail("unexpected download"))
    monkeypatch.setattr(sys, "argv", ["tools.setup.download_models.py", "--check"])
    with pytest.raises(SystemExit) as exc:
        models.main()
    assert all(name in str(exc.value) for name in models.FILES)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("case", ["interrupted", "truncated", "oversize", "wrong_hash", "valid"])
def test_model_replacement_is_verified_and_atomic(tmp_path, monkeypatch, case):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    data = b"valid"
    model = models.Model("https://server.invalid/model", len(data), hashlib.sha256(data).hexdigest())
    name = "model.onnx"
    target = tmp_path / name
    target.write_bytes(b"old")
    downloaded = []

    def chunks(_chunk_size):
        yield data[:2]
        assert target.read_bytes() == b"old"
        if case == "interrupted":
            raise ConnectionError
        yield {"truncated": b"", "oversize": b"long", "wrong_hash": b"bad"}.get(case, data[2:])

    @contextmanager
    def response(url, **kwargs):
        downloaded.append(url)
        yield SimpleNamespace(iter_content=chunks, raise_for_status=lambda: None)

    monkeypatch.setattr(models.requests, "get", response)
    with pytest.raises(ValueError, match="--repair"):
        models.install(name, model)
    assert not downloaded
    if case == "valid":
        models.install(name, model, repair=True)
        assert target.read_bytes() == data
    else:
        with pytest.raises(ConnectionError if case == "interrupted" else ValueError):
            models.install(name, model, repair=True)
        assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]
    assert downloaded == [model.url]
