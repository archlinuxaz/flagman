"""Tests for the Flagman CLI entry point."""

from __future__ import annotations

from pathlib import Path

import pytest

import flagman.cli as cli
from flagman.aur import AurError
from flagman.checker import CheckOutcome, CheckStatus


def write_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text("example-package\n", encoding="utf-8")
    exceptions_file = tmp_path / "exceptions.txt"
    exceptions_file.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "PACKAGES_FILE", packages_file)
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", exceptions_file)


def test_main_reports_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "PACKAGES_FILE", tmp_path / "missing.txt")
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", tmp_path / "exceptions.txt")

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "Starting Flagman." in output
    assert "Configuration error:" in output


def test_main_loads_packages_and_finishes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    captured: dict[str, object] = {}

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        client: object,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["packages"] = packages
        captured["exclusions"] = exclusions
        captured["dry_run"] = dry_run
        return [
            CheckOutcome(
                package="example-package",
                status=CheckStatus.WOULD_FLAG,
                package_version="1.2.0-1",
                upstream_version="1.3.0",
            )
        ]

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main(["--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "INFO  Starting Flagman." in output
    assert "INFO  Dry run: no packages will be flagged." in output
    assert "INFO  Loaded 1 packages." in output
    assert "INFO  Flagman finished." in output
    assert captured["packages"] == ["example-package"]
    assert captured["dry_run"] is True


def test_main_dry_run_does_not_authenticate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_USERNAME_ENV, raising=False)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)

    class NoLoginClient:
        def login(self, username: str, password: str) -> None:
            raise AssertionError("dry run must not authenticate")

    monkeypatch.setattr(cli, "AurClient", lambda: NoLoginClient())
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda packages, exclusions, client, *, dry_run: [],
    )

    assert cli.main(["--dry-run"]) == 0


def test_main_requires_credentials_for_live_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_USERNAME_ENV, raising=False)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)

    assert cli.main([]) == 1
    output = capsys.readouterr().out
    assert "AUR credentials are required" in output
    assert "Flagman finished." in output


def test_main_authenticates_and_flags_in_live_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.setenv(cli.AUR_USERNAME_ENV, "alice")
    monkeypatch.setenv(cli.AUR_PASSWORD_ENV, "secret")
    captured: dict[str, object] = {}

    class FakeClient:
        def __init__(self) -> None:
            self.login_calls: list[tuple[str, str]] = []

        def login(self, username: str, password: str) -> None:
            self.login_calls.append((username, password))

    client = FakeClient()
    monkeypatch.setattr(cli, "AurClient", lambda: client)

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        run_client: FakeClient,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["client"] = run_client
        captured["dry_run"] = dry_run
        return [
            CheckOutcome(
                package="example-package",
                status=CheckStatus.FLAGGED,
                package_version="1.2.0-1",
                upstream_version="1.3.0",
            )
        ]

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main([]) == 0
    output = capsys.readouterr().out
    assert client.login_calls == [("alice", "secret")]
    assert captured == {"client": client, "dry_run": False}
    assert "Authenticated with the AUR as alice." in output
    assert "Flagman finished." in output


def test_main_reports_login_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.setenv(cli.AUR_USERNAME_ENV, "alice")
    monkeypatch.setenv(cli.AUR_PASSWORD_ENV, "wrong")

    class FailingClient:
        def login(self, username: str, password: str) -> None:
            raise AurError("bad password")

    monkeypatch.setattr(cli, "AurClient", lambda: FailingClient())

    assert cli.main([]) == 1
    output = capsys.readouterr().out
    assert "AUR login failed: bad password" in output
    assert "Flagman finished." in output


def test_main_returns_failure_when_check_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda *args, **kwargs: [CheckOutcome(package="example-package", status=CheckStatus.ERROR)],
    )

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "Flagman finished." in output


def test_main_reports_aur_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)

    def fail_run_checks(*args: object, **kwargs: object) -> list[CheckOutcome]:
        raise AurError("RPC down")

    monkeypatch.setattr(cli, "run_checks", fail_run_checks)

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "AUR request failed: RPC down" in output
    assert "Flagman finished." in output
