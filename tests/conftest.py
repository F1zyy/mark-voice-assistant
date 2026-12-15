"""Offline defaults for all regressions, including a developer's full desktop venv."""

import pytest
import requests


@pytest.fixture(autouse=True)
def block_unexpected_http(monkeypatch):
    # A forgotten model/API stub must fail here, not talk to the user's real services.
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")

    def unexpected_http(*args, **kwargs):
        pytest.fail("Unexpected HTTP request in an offline test; stub the transport.")

    monkeypatch.setattr(requests.Session, "send", unexpected_http)
