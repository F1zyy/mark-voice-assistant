"""The advertised layout and entry points must work without hardware."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from mark.paths import ROOT, diagnostic_file, local_file


def test_source_and_manual_scripts_are_not_loose_root_files():
    assert not list(ROOT.glob("*.py"))
    assert (ROOT / "pyproject.toml").is_file()
    assert {path.name for path in ROOT.glob("*.bat")} == {
        "start_mark.bat", "stop_mark.bat", "start_server.bat", "start_brain.bat",
    }


def test_default_data_does_not_create_dirs_while_resolving(tmp_path):
    target = tmp_path / ".mark-data" / "reminders.json"
    assert local_file("reminders.json", root=tmp_path, create=False) == target
    assert not target.parent.exists()
    assert local_file("reminders.json", root=tmp_path) == target
    assert target.parent.is_dir()


def test_legacy_and_explicit_locations_are_not_migrated(tmp_path):
    legacy = tmp_path / "reminders.json"
    legacy.write_text("[]", encoding="utf-8")
    assert local_file("reminders.json", root=tmp_path) == legacy
    default = tmp_path / ".mark-data" / "reminders.json"
    assert not default.exists()
    assert legacy.read_text() == "[]"
    explicit = tmp_path / "custom" / "foo.json"
    assert local_file("custom/foo.json", root=tmp_path) == explicit
    assert local_file(explicit, root=tmp_path) == explicit


def test_old_diagnostic_wav_is_read_but_new_output_writes_to_data_dir(tmp_path):
    old = tmp_path / "models" / "test_voice.wav"
    old.parent.mkdir()
    old.write_bytes(b"old")
    assert diagnostic_file(old.name, root=tmp_path) == old
    new = diagnostic_file(old.name, output=True, root=tmp_path)
    assert new == tmp_path / ".mark-data" / "diagnostics" / old.name
    new.write_bytes(b"new")
    assert diagnostic_file(new.name, root=tmp_path) == new and old.read_bytes() == b"old"
    with pytest.raises(ValueError):
        diagnostic_file("../outside.wav", output=True, root=tmp_path)


@pytest.mark.parametrize("command", ["desktop", "phone", "core", "brain", "download-models"])
def test_public_help_never_starts_runtime(tmp_path, command):
    proc = subprocess.run(
        [sys.executable, "-m", "mark", command, "--help"], cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"},
        capture_output=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert b"usage:" in proc.stdout
    assert not list(tmp_path.iterdir())


def test_phone_server_can_import_without_windows_runtime(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-c", (
            "import sys; import mark.phone.server; "
            "assert not any(name.startswith('mark.desktop.') for name in sys.modules)"
        )], cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
