"""Tests for safe nvchecker execution and output parsing."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import flagman.nvchecker as nvchecker_module
from flagman.nvchecker import (
    GITHUB_TOKEN_ENV,
    NVCHECKER_CONFIG_NAME,
    NvcheckerError,
    NvcheckerRateLimitError,
    load_nvchecker_config,
    run_nvchecker,
    select_entry_name,
)


def write_config(tmp_path: Path, text: str) -> Path:
    config_path = tmp_path / NVCHECKER_CONFIG_NAME
    config_path.write_text(text, encoding="utf-8")
    return config_path


def event_line(event: str, name: str, version: str | None = None, **extra: object) -> str:
    payload: dict[str, object] = {"event": event, "name": name, **extra}
    if version is not None:
        payload["version"] = version
    return json.dumps(payload)


def test_select_entry_name_prefers_package_name() -> None:
    config = {
        "other": {"source": "manual", "manual": "1.0"},
        "example-package": {"source": "manual", "manual": "2.0"},
    }

    assert select_entry_name(config, "example-package", "base-package") == "example-package"


def test_select_entry_name_uses_package_base() -> None:
    config = {"base-package": {"source": "manual", "manual": "2.0"}}

    assert select_entry_name(config, "split-package", "base-package") == "base-package"


def test_select_entry_name_uses_single_entry_fallback() -> None:
    config = {"some-entry": {"source": "manual", "manual": "2.0"}}

    assert select_entry_name(config, "example-package", "example-package") == "some-entry"


def test_select_entry_name_rejects_ambiguity() -> None:
    config = {
        "first": {"source": "manual", "manual": "1.0"},
        "second": {"source": "manual", "manual": "2.0"},
    }

    with pytest.raises(NvcheckerError, match="Cannot determine nvchecker entry"):
        select_entry_name(config, "example-package", "example-package")


def test_run_nvchecker_returns_updated_version(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )
    captured: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured["kwargs"] = kwargs
        sanitized_path = Path(command[-1])
        assert sanitized_path.exists()
        captured["sanitized"] = sanitized_path.read_text(encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=event_line("updated", "example-package", "2.0", old_version=None) + "\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    version = run_nvchecker(config_path, "example-package", "example-package")

    assert version == "2.0"
    command = captured["command"]
    assert isinstance(command, list)
    assert command[:6] == [
        sys.executable,
        "-m",
        "nvchecker",
        "--logger=json",
        "--failures",
        "-c",
    ]
    assert captured["kwargs"]["cwd"] == tmp_path
    assert "-k" not in command
    assert "[example-package]" in captured["sanitized"]
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


def test_run_nvchecker_uses_github_token_keyfile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    token = 'ghp_test"token\\with_specials'
    monkeypatch.setenv(GITHUB_TOKEN_ENV, token)
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )
    captured: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        keyfile_path = Path(command[command.index("-k") + 1])
        assert keyfile_path.exists()
        assert stat.S_IMODE(keyfile_path.stat().st_mode) == 0o600
        with keyfile_path.open("rb") as handle:
            captured["keyfile"] = tomllib.load(handle)
        captured["keyfile_path"] = keyfile_path
        captured["env"] = kwargs["env"]
        config_text = Path(command[command.index("-c") + 1]).read_text(encoding="utf-8")
        assert token not in config_text
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=event_line("updated", "example-package", "2.0") + "\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_nvchecker(config_path, "example-package", "example-package") == "2.0"
    assert captured["keyfile"] == {"keys": {"github.com": token}}
    env = captured["env"]
    assert isinstance(env, dict)
    assert GITHUB_TOKEN_ENV not in env
    assert not Path(captured["keyfile_path"]).exists()
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


@pytest.mark.parametrize("token", ["", "   \n"])
def test_run_nvchecker_ignores_blank_github_token(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    token: str,
) -> None:
    monkeypatch.setenv(GITHUB_TOKEN_ENV, token)
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert "-k" not in command
        assert kwargs["env"] is None
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=event_line("updated", "example-package", "2.0") + "\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_nvchecker(config_path, "example-package", "example-package") == "2.0"
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


def test_run_nvchecker_removes_keyfile_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(GITHUB_TOKEN_ENV, "ghp_test_token")
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )
    captured_keyfile: list[Path] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured_keyfile.append(Path(command[command.index("-k") + 1]))
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(NvcheckerError, match="nvchecker exited with code 1: boom"):
        run_nvchecker(config_path, "example-package", "example-package")
    assert captured_keyfile and not captured_keyfile[0].exists()
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


def test_run_nvchecker_cleans_up_when_keyfile_creation_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(GITHUB_TOKEN_ENV, "ghp_test_token")
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fail_keyfile(directory: Path, token: str) -> Path:
        raise NvcheckerError("disk full")

    monkeypatch.setattr(nvchecker_module, "_write_keyfile", fail_keyfile)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("nvchecker must not start without a keyfile")
        ),
    )

    with pytest.raises(NvcheckerError, match="disk full"):
        run_nvchecker(config_path, "example-package", "example-package")
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


def test_run_nvchecker_accepts_up_to_date_event(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=event_line("up-to-date", "example-package", "2.0") + "\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_nvchecker(config_path, "example-package", "example-package") == "2.0"


def test_run_nvchecker_sanitizes_stateful_config_keys(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        """[__config__]
oldver = "old.json"
newver = "new.json"
keyfile = "keys.toml"
max_concurrency = 4

[__config__.source.npm]
registry = "https://registry.example.invalid"

[example-package]
source = "npm"
npm = "example"
prefix = "v"
""",
    )
    captured_text = ""

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal captured_text
        captured_text = Path(command[-1]).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=event_line("updated", "example-package", "2.0") + "\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_nvchecker(config_path, "example-package", "example-package") == "2.0"
    assert "oldver" not in captured_text
    assert "newver" not in captured_text
    assert "keyfile" not in captured_text
    assert "max_concurrency = 4" in captured_text
    assert "[__config__.source.npm]" in captured_text
    assert "[example-package]" in captured_text
    assert 'prefix = "v"' in captured_text


def test_run_nvchecker_refuses_cmd_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "cmd"\ncmd = "touch should-not-exist"\n',
    )

    def fail_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("nvchecker must not be started for cmd sources")

    monkeypatch.setattr(subprocess, "run", fail_run)

    with pytest.raises(NvcheckerError, match="cmd"):
        run_nvchecker(config_path, "example-package", "example-package")
    assert not (tmp_path / "should-not-exist").exists()


def test_run_nvchecker_refuses_cmd_in_another_entry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        """[example-package]
source = "manual"
manual = "2.0"

[other]
source = "cmd"
cmd = "true"
""",
    )

    def fail_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("unexpected nvchecker run")

    monkeypatch.setattr(subprocess, "run", fail_run)

    with pytest.raises(NvcheckerError, match="cmd"):
        run_nvchecker(config_path, "example-package", "example-package")


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    [
        (1, "", "config error"),
        (3, event_line("no-result", "example-package", error="boom") + "\n", ""),
        (0, event_line("no-result", "example-package", error="boom") + "\n", ""),
        (0, event_line("updated", "other-entry", "2.0") + "\n", ""),
        (0, "not json\n", ""),
        (3, "", "HTTPError(403, 'Forbidden')\n"),
    ],
)
def test_run_nvchecker_failures_raise_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    returncode: int,
    stdout: str,
    stderr: str,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(NvcheckerError) as exc_info:
        run_nvchecker(config_path, "example-package", "example-package")
    assert not isinstance(exc_info.value, NvcheckerRateLimitError)
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    [
        (
            3,
            "",
            event_line("rate limited, resetting at now", "example-package", level="error") + "\n",
        ),
        (
            0,
            event_line(
                "up-to-date",
                "example-package",
                "2.0",
                level="error",
                error="HTTPError(403, 'Forbidden') rate limit exceeded",
            )
            + "\n",
            "",
        ),
        (3, "", "HTTPError(429, 'Too Many Requests')\n"),
    ],
)
def test_run_nvchecker_reports_rate_limits(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    returncode: int,
    stdout: str,
    stderr: str,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(NvcheckerRateLimitError):
        run_nvchecker(config_path, "example-package", "example-package")
    assert list(tmp_path.glob(".flagman-nvchecker-*")) == []


def test_run_nvchecker_timeout_raises_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = write_config(
        tmp_path,
        '[example-package]\nsource = "manual"\nmanual = "2.0"\n',
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, 180)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(NvcheckerError, match="timed out"):
        run_nvchecker(config_path, "example-package", "example-package")


def test_invalid_toml_raises_error(tmp_path: Path) -> None:
    config_path = write_config(tmp_path, "this is not toml [[[")

    with pytest.raises(NvcheckerError, match="Failed to parse"):
        load_nvchecker_config(config_path)
