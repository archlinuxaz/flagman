"""Tests for package checking behavior."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

import flagman.checker as checker
from flagman.aur import AurError, AurPackage
from flagman.checker import CheckStatus, check_package, run_checks
from flagman.nvchecker import NVCHECKER_CONFIG_NAME, NvcheckerError, NvcheckerRateLimitError


class FakeClient:
    def __init__(
        self,
        packages: dict[str, AurPackage] | None = None,
        repository_creator: Any = None,
    ) -> None:
        self.packages = packages or {}
        self.repository_creator = repository_creator
        self.requested_names: list[list[str]] = []
        self.repository_calls: list[tuple[str, Path]] = []
        self.flag_calls: list[tuple[str, str]] = []
        self.flag_error: Exception | None = None

    def fetch_package_info(self, names: list[str]) -> dict[str, AurPackage]:
        self.requested_names.append(list(names))
        return {name: self.packages[name] for name in names if name in self.packages}

    def fetch_repository(self, package_base: str, destination: Path) -> None:
        self.repository_calls.append((package_base, destination))
        if self.repository_creator is not None:
            self.repository_creator(package_base, destination)
        else:
            destination.mkdir(parents=True, exist_ok=True)

    def flag_package(self, package_base: str, comment: str) -> None:
        if self.flag_error is not None:
            raise self.flag_error
        self.flag_calls.append((package_base, comment))


def make_package(
    name: str = "example-package",
    version: str = "1.2.0-1",
    *,
    package_base: str | None = None,
    out_of_date: int | None = None,
) -> AurPackage:
    return AurPackage(
        name=name,
        package_base=package_base or name,
        version=version,
        out_of_date=out_of_date,
    )


def test_already_flagged_package_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient()

    def fail_nvchecker(*args: object, **kwargs: object) -> str:
        raise AssertionError("nvchecker must not run for already flagged packages")

    monkeypatch.setattr(checker, "run_nvchecker", fail_nvchecker)

    for dry_run in (False, True):
        with caplog.at_level(logging.INFO):
            outcome = check_package(
                "example-package",
                make_package(out_of_date=1700000000),
                client,
                dry_run=dry_run,
            )

        assert outcome.status is CheckStatus.ALREADY_FLAGGED
        assert client.repository_calls == []
        assert client.flag_calls == []
        assert "Package is already flagged. Skipping." in caplog.text
        assert "Would flag" not in caplog.text


def test_excluded_package_is_skipped_before_aur_query(
    caplog: pytest.LogCaptureFixture,
) -> None:
    included = make_package("included-package", out_of_date=1700000000)
    client = FakeClient({"included-package": included})

    with caplog.at_level(logging.INFO):
        outcomes = run_checks(
            ["excluded-package", "included-package"],
            {"excluded-package"},
            client,  # type: ignore[arg-type]
        )

    assert [outcome.status for outcome in outcomes] == [
        CheckStatus.EXCLUDED,
        CheckStatus.ALREADY_FLAGGED,
    ]
    assert client.requested_names == [["included-package"]]
    assert "excluded-package is excluded" in caplog.text


@pytest.mark.parametrize(
    "package_name",
    [
        "example-git",
        "example-svn",
        "example-hg",
        "example-bzr",
        "example-cvs",
        "example-darcs",
        "example-fossil",
        "Example-GIT",
    ],
)
def test_vcs_packages_are_skipped_before_aur_query(
    package_name: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient()

    def fail_nvchecker(*args: object, **kwargs: object) -> str:
        raise AssertionError("nvchecker must not run for skipped packages")

    monkeypatch.setattr(checker, "run_nvchecker", fail_nvchecker)

    with caplog.at_level(logging.INFO):
        outcomes = run_checks([package_name], set(), client)  # type: ignore[arg-type]

    assert [outcome.status for outcome in outcomes] == [CheckStatus.SKIPPED]
    assert client.requested_names == []
    assert client.repository_calls == []
    assert f"Package {package_name} has a VCS suffix" in caplog.text


def test_split_package_from_vcs_base_is_skipped_without_repository_clone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    package = make_package("example-tools", package_base="example-git")
    client = FakeClient({"example-tools": package})

    with caplog.at_level(logging.INFO):
        outcomes = run_checks(["example-tools"], set(), client)  # type: ignore[arg-type]

    assert [outcome.status for outcome in outcomes] == [CheckStatus.SKIPPED]
    assert client.requested_names == [["example-tools"]]
    assert client.repository_calls == []
    assert "Package example-git has a VCS suffix (-git). Skipping." in caplog.text


@pytest.mark.parametrize("package_name", ["git", "git-tools", "example-bin", "example-binutils"])
def test_names_not_ending_in_skipped_suffix_are_checked(
    package_name: str,
) -> None:
    package = make_package(package_name, out_of_date=1700000000)
    client = FakeClient({package_name: package})

    outcomes = run_checks([package_name], set(), client)  # type: ignore[arg-type]

    assert [outcome.status for outcome in outcomes] == [CheckStatus.ALREADY_FLAGGED]
    assert client.requested_names == [[package_name]]


def fetch_repo_without_nvchecker(package_base: str, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "PKGBUILD").write_text("pkgname=example-package\n", encoding="utf-8")


def test_missing_nvchecker_config_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=fetch_repo_without_nvchecker)

    def fail_nvchecker(*args: object, **kwargs: object) -> str:
        raise AssertionError("nvchecker must not run when config is missing")

    monkeypatch.setattr(checker, "run_nvchecker", fail_nvchecker)

    with caplog.at_level(logging.INFO):
        outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.MISSING_NVCHECKER_CONFIG
    assert "No .nvchecker.toml found. Skipping." in caplog.text
    assert "Would flag" not in caplog.text


def create_repo_with_nvchecker(package_base: str, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    (destination / NVCHECKER_CONFIG_NAME).write_text(
        '[example-package]\nsource = "manual"\nmanual = "1.3.0"\n',
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("upstream_version", "expected_status"),
    [
        ("1.3.0", CheckStatus.WOULD_FLAG),
        ("1.2.0", CheckStatus.UP_TO_DATE),
        ("1.1.0", CheckStatus.UP_TO_DATE),
    ],
)
def test_version_comparison_reports_expected_status(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    upstream_version: str,
    expected_status: CheckStatus,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: upstream_version)

    with caplog.at_level(logging.INFO):
        outcome = check_package(
            "example-package",
            make_package(),
            client,  # type: ignore[arg-type]
            dry_run=True,
        )

    assert outcome.status is expected_status
    assert outcome.package_version == "1.2.0-1"
    assert outcome.upstream_version == upstream_version
    assert client.flag_calls == []
    if expected_status is CheckStatus.WOULD_FLAG:
        assert "Result: Would flag as out-of-date." in caplog.text
    else:
        assert "Result: Up to date." in caplog.text
        assert "Would flag" not in caplog.text


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (AurError("clone failed"), "Version check failed: clone failed"),
        (NvcheckerError("check failed"), "Version check failed: check failed"),
        (TimeoutError("timed out"), "Version check failed: timed out"),
    ],
)
def test_failed_version_check_never_produces_outdated_result(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
    message: str,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)

    def fail_nvchecker(*args: object, **kwargs: object) -> str:
        raise failure

    monkeypatch.setattr(checker, "run_nvchecker", fail_nvchecker)

    with caplog.at_level(logging.INFO):
        outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.ERROR
    assert outcome.upstream_version is None
    assert message in caplog.text
    assert "Would flag" not in caplog.text


def test_rate_limited_version_check_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)

    def fail_rate_limited(*args: object, **kwargs: object) -> str:
        raise NvcheckerRateLimitError("nvchecker exited with code 3: rate limited")

    monkeypatch.setattr(checker, "run_nvchecker", fail_rate_limited)

    with caplog.at_level(logging.INFO):
        outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.RATE_LIMITED
    assert outcome.package_version == "1.2.0-1"
    assert outcome.upstream_version is None
    assert client.flag_calls == []
    assert "rate limited" in caplog.text.lower()
    assert "GITHUB_TOKEN" in caplog.text
    assert "Would flag" not in caplog.text


def test_outdated_package_is_flagged_in_live_mode(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.3.0")

    with caplog.at_level(logging.INFO):
        outcome = check_package(
            "example-package",
            make_package(),
            client,  # type: ignore[arg-type]
            dry_run=False,
        )

    assert outcome.status is CheckStatus.FLAGGED
    assert outcome.package_version == "1.2.0-1"
    assert outcome.upstream_version == "1.3.0"
    assert len(client.flag_calls) == 1
    package_base, comment = client.flag_calls[0]
    assert package_base == "example-package"
    assert "1.3.0" in comment
    assert "1.2.0-1" in comment
    assert "Result: Flagged as out-of-date." in caplog.text
    assert "Would flag" not in caplog.text


def test_check_package_defaults_to_live_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.3.0")

    outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.FLAGGED
    assert len(client.flag_calls) == 1


def test_run_checks_dry_run_never_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeClient(
        {"example-package": make_package()},
        repository_creator=create_repo_with_nvchecker,
    )
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.3.0")

    outcomes = run_checks(
        ["example-package"],
        set(),
        client,  # type: ignore[arg-type]
        dry_run=True,
    )

    assert [outcome.status for outcome in outcomes] == [CheckStatus.WOULD_FLAG]
    assert client.flag_calls == []


def test_up_to_date_package_is_not_flagged_in_live_mode(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.2.0")

    with caplog.at_level(logging.INFO):
        outcome = check_package(
            "example-package",
            make_package(),
            client,  # type: ignore[arg-type]
            dry_run=False,
        )

    assert outcome.status is CheckStatus.UP_TO_DATE
    assert client.flag_calls == []
    assert "Result: Up to date." in caplog.text


def test_flagging_failure_is_reported_as_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    client.flag_error = AurError("flag request rejected")
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.3.0")

    with caplog.at_level(logging.INFO):
        outcome = check_package(
            "example-package",
            make_package(),
            client,  # type: ignore[arg-type]
            dry_run=False,
        )

    assert outcome.status is CheckStatus.ERROR
    assert outcome.upstream_version == "1.3.0"
    assert "Flagging failed: flag request rejected" in caplog.text
    assert "Result: Flagged" not in caplog.text


def test_split_packages_sharing_a_base_are_flagged_once(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    packages = {
        "first": make_package("first", package_base="shared-base"),
        "second": make_package("second", package_base="shared-base"),
    }
    client = FakeClient(packages, repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "1.3.0")

    with caplog.at_level(logging.INFO):
        outcomes = run_checks(
            ["first", "second"],
            set(),
            client,  # type: ignore[arg-type]
            dry_run=False,
        )

    assert [outcome.status for outcome in outcomes] == [
        CheckStatus.FLAGGED,
        CheckStatus.ALREADY_FLAGGED,
    ]
    assert len(client.flag_calls) == 1
    assert client.flag_calls[0][0] == "shared-base"
    assert "already flagged in this run" in caplog.text


def test_repository_fetch_failure_is_reported_as_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient()

    def fail_fetch(package_base: str, destination: Path) -> None:
        raise AurError("git clone failed")

    monkeypatch.setattr(client, "fetch_repository", fail_fetch)

    with caplog.at_level(logging.INFO):
        outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.ERROR
    assert "Version check failed: git clone failed" in caplog.text
    assert "Would flag" not in caplog.text


def test_empty_upstream_version_is_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient(repository_creator=create_repo_with_nvchecker)
    monkeypatch.setattr(checker, "run_nvchecker", lambda *args: "   ")

    with caplog.at_level(logging.INFO):
        outcome = check_package("example-package", make_package(), client)  # type: ignore[arg-type]

    assert outcome.status is CheckStatus.ERROR
    assert "Version comparison failed" in caplog.text
    assert "Would flag" not in caplog.text


def test_package_missing_from_rpc_is_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeClient({})

    with caplog.at_level(logging.INFO):
        outcomes = run_checks(["missing-package"], set(), client)  # type: ignore[arg-type]

    assert len(outcomes) == 1
    assert outcomes[0].status is CheckStatus.NOT_FOUND
    assert "was not found in the AUR" in caplog.text


def test_run_checks_preserves_package_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = {
        "first": make_package("first", out_of_date=1700000000),
        "third": make_package("third", out_of_date=1700000000),
    }
    client = FakeClient(packages)

    def fail_nvchecker(*args: object, **kwargs: object) -> str:
        raise AssertionError("unexpected nvchecker call")

    monkeypatch.setattr(checker, "run_nvchecker", fail_nvchecker)

    outcomes = run_checks(
        ["first", "second", "third"],
        {"second"},
        client,  # type: ignore[arg-type]
    )

    assert [outcome.package for outcome in outcomes] == ["first", "second", "third"]
    assert [outcome.status for outcome in outcomes] == [
        CheckStatus.ALREADY_FLAGGED,
        CheckStatus.EXCLUDED,
        CheckStatus.ALREADY_FLAGGED,
    ]
