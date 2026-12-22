"""Shared test configuration.

All network and subprocess interactions are blocked by default. Tests that need
to exercise those code paths must install explicit fakes.
"""

from __future__ import annotations

import subprocess
import urllib.request

import pytest

from flagman.nvchecker import GITHUB_TOKEN_ENV


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ambient GitHub tokens from changing test behavior."""
    monkeypatch.delenv(GITHUB_TOKEN_ENV, raising=False)


@pytest.fixture(autouse=True)
def block_external_interactions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any test that accidentally performs real network or process calls."""

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("Unexpected external interaction during test")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fail)
    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)
    monkeypatch.setattr(subprocess, "call", fail)
    monkeypatch.setattr(subprocess, "check_call", fail)
    monkeypatch.setattr(subprocess, "check_output", fail)
