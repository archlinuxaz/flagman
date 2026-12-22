"""Tests for the flagman CLI entry point."""

from __future__ import annotations

from pathlib import Path

import pytest

import flagman.cli as cli
from flagman.aur import AurError, AurPackage
from flagman.checker import CheckOutcome, CheckStatus


class FakeClient:
    def __init__(
        self,
        owned: list[AurPackage] | None = None,
        *,
        owned_error: Exception | None = None,
        login_error: Exception | None = None,
    ) -> None:
        self.owned_packages = list(owned) if owned else []
        self.owned_error = owned_error
        self.login_error = login_error
        self.owned_queries: list[str] = []
        self.login_calls: list[tuple[str, str]] = []

    def fetch_owned_packages(self, maintainer: str) -> list[AurPackage]:
        self.owned_queries.append(maintainer)
        if self.owned_error is not None:
            raise self.owned_error
        return list(self.owned_packages)

    def login(self, username: str, password: str) -> None:
        self.login_calls.append((username, password))
        if self.login_error is not None:
            raise self.login_error


def make_owned_package(name: str = "owned-package") -> AurPackage:
    return AurPackage(
        name=name,
        package_base=name,
        version="1.0-1",
        out_of_date=None,
    )


def write_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    packages_text: str = "example-package\n",
) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text(packages_text, encoding="utf-8")
    exceptions_file = tmp_path / "exceptions.txt"
    exceptions_file.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "PACKAGES_FILE", packages_file)
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", exceptions_file)


def set_username(monkeypatch: pytest.MonkeyPatch, username: str = "alice") -> None:
    monkeypatch.setenv(cli.AUR_USERNAME_ENV, username)


def install_client(
    monkeypatch: pytest.MonkeyPatch,
    client: FakeClient | None = None,
) -> FakeClient:
    client = client if client is not None else FakeClient()
    monkeypatch.setattr(cli, "AurClient", lambda: client)
    return client


def test_main_loads_additional_packages_from_custom_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    packages_file = tmp_path / "custom-packages.txt"
    packages_file.write_text("custom-package\n", encoding="utf-8")
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", tmp_path / "missing-exceptions.txt")
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    client = install_client(monkeypatch)
    captured: dict[str, object] = {}

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        run_client: object,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["packages"] = packages
        captured["exclusions"] = exclusions
        captured["dry_run"] = dry_run
        return []

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main(["--dry-run", "--packages-file", str(packages_file)]) == 0
    assert captured == {"packages": ["custom-package"], "exclusions": set(), "dry_run": True}
    assert client.owned_queries == ["alice"]
    assert client.login_calls == []
    output = capsys.readouterr().out
    assert "Loaded 1 packages: 0 owned, 1 additional." in output


def test_main_includes_owned_packages_and_deduplicates_additional(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch, "example-package\nowned-b\n")
    set_username(monkeypatch)
    client = install_client(
        monkeypatch,
        FakeClient(
            [
                make_owned_package("owned-b"),
                make_owned_package("owned-a"),
                make_owned_package("owned-a"),
            ]
        ),
    )
    captured: dict[str, object] = {}

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        run_client: object,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["packages"] = packages
        return []

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main(["--dry-run"]) == 0
    assert captured["packages"] == ["owned-a", "owned-b", "example-package"]
    assert client.owned_queries == ["alice"]
    output = capsys.readouterr().out
    assert "Loaded 3 packages: 2 owned, 1 additional." in output


def test_main_allows_missing_packages_file_with_owned_packages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "PACKAGES_FILE", tmp_path / "missing-packages.txt")
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", tmp_path / "missing-exceptions.txt")
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch, FakeClient([make_owned_package("owned-package")]))
    captured: dict[str, object] = {}

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        run_client: object,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["packages"] = packages
        return []

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main(["--dry-run"]) == 0
    assert captured["packages"] == ["owned-package"]
    output = capsys.readouterr().out
    assert "not found; no additional packages loaded." in output
    assert "Loaded 1 packages: 1 owned, 0 additional." in output


def test_main_allows_missing_exceptions_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text("example-package\n", encoding="utf-8")
    monkeypatch.setattr(cli, "PACKAGES_FILE", packages_file)
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", tmp_path / "missing-exceptions.txt")
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch)
    captured: dict[str, object] = {}

    def fake_run_checks(
        packages: list[str],
        exclusions: set[str],
        run_client: object,
        *,
        dry_run: bool,
    ) -> list[CheckOutcome]:
        captured["exclusions"] = exclusions
        return []

    monkeypatch.setattr(cli, "run_checks", fake_run_checks)

    assert cli.main(["--dry-run"]) == 0
    assert captured["exclusions"] == set()


def test_main_reports_empty_package_list_as_noop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text("# no packages yet\n", encoding="utf-8")
    monkeypatch.setattr(cli, "PACKAGES_FILE", packages_file)
    monkeypatch.setattr(cli, "EXCEPTIONS_FILE", tmp_path / "missing-exceptions.txt")
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    client = install_client(monkeypatch)

    assert cli.main([]) == 0
    assert client.owned_queries == ["alice"]
    assert client.login_calls == []
    output = capsys.readouterr().out
    assert "No packages configured or owned. Nothing to do." in output
    assert "flagman finished." in output


def test_parse_args_defaults_dry_run_to_false() -> None:
    args = cli.parse_args([])

    assert args.dry_run is False
    assert args.packages_file == cli.PACKAGES_FILE
    assert args.exceptions_file == cli.EXCEPTIONS_FILE


def test_main_reports_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch, "invalid package name\n")
    monkeypatch.setattr(
        cli,
        "AurClient",
        lambda: (_ for _ in ()).throw(AssertionError("invalid config must fail before AUR access")),
    )

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "Starting flagman." in output
    assert "Configuration error:" in output


def test_main_loads_packages_and_finishes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch)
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
    assert "INFO  Starting flagman." in output
    assert "INFO  Dry run: no packages will be flagged." in output
    assert "INFO  Loaded 1 packages: 0 owned, 1 additional." in output
    assert "INFO  flagman finished." in output
    assert captured["packages"] == ["example-package"]
    assert captured["dry_run"] is True


def test_main_dry_run_does_not_authenticate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    client = install_client(monkeypatch, FakeClient([make_owned_package("owned-package")]))
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda packages, exclusions, client, *, dry_run: [],
    )

    assert cli.main(["--dry-run"]) == 0
    assert client.owned_queries == ["alice"]
    assert client.login_calls == []
    output = capsys.readouterr().out
    assert "alice" not in output


@pytest.mark.parametrize("argv", [[], ["--dry-run"]])
def test_main_requires_username(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_USERNAME_ENV, raising=False)
    monkeypatch.setattr(
        cli,
        "AurClient",
        lambda: (_ for _ in ()).throw(AssertionError("AUR client must not be created")),
    )

    assert cli.main(argv) == 1
    output = capsys.readouterr().out
    assert "AUR username is required" in output
    assert "flagman finished." in output


def test_main_requires_password_for_live_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    set_username(monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    client = install_client(monkeypatch, FakeClient([make_owned_package("owned-package")]))

    assert cli.main([]) == 1
    assert client.login_calls == []
    output = capsys.readouterr().out
    assert "AUR password is required" in output
    assert "flagman finished." in output


def test_main_reports_owned_package_fetch_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    set_username(monkeypatch)
    client = install_client(monkeypatch, FakeClient(owned_error=AurError("RPC down")))
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("checks must not run when owned packages cannot be fetched")
        ),
    )

    assert cli.main(["--dry-run"]) == 1
    assert client.login_calls == []
    output = capsys.readouterr().out
    assert "AUR request failed: RPC down" in output
    assert "flagman finished." in output


def test_main_authenticates_and_flags_in_live_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    set_username(monkeypatch)
    monkeypatch.setenv(cli.AUR_PASSWORD_ENV, "secret")
    client = install_client(monkeypatch, FakeClient([make_owned_package("owned-package")]))
    captured: dict[str, object] = {}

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
    assert "Authenticated with the AUR." in output
    assert "alice" not in output
    assert "secret" not in output
    assert "flagman finished." in output


def test_main_reports_login_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    set_username(monkeypatch)
    monkeypatch.setenv(cli.AUR_PASSWORD_ENV, "wrong")
    install_client(monkeypatch, FakeClient(login_error=AurError("bad password")))

    assert cli.main([]) == 1
    output = capsys.readouterr().out
    assert "AUR login failed: bad password" in output
    assert "wrong" not in output
    assert "flagman finished." in output


def test_main_returns_failure_when_check_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch)
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda *args, **kwargs: [CheckOutcome(package="example-package", status=CheckStatus.ERROR)],
    )

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "flagman finished." in output


def test_main_succeeds_when_checks_are_rate_limited(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch)
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda *args, **kwargs: [
            CheckOutcome(package="example-package", status=CheckStatus.RATE_LIMITED)
        ],
    )

    assert cli.main(["--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "flagman finished." in output


def test_main_reports_aur_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(tmp_path, monkeypatch)
    monkeypatch.delenv(cli.AUR_PASSWORD_ENV, raising=False)
    set_username(monkeypatch)
    install_client(monkeypatch)

    def fail_run_checks(*args: object, **kwargs: object) -> list[CheckOutcome]:
        raise AurError("RPC down")

    monkeypatch.setattr(cli, "run_checks", fail_run_checks)

    assert cli.main(["--dry-run"]) == 1
    output = capsys.readouterr().out
    assert "AUR request failed: RPC down" in output
    assert "flagman finished." in output
