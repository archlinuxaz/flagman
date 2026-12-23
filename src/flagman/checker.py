"""Package checking and flagging orchestration."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from flagman.aur import AurClient, AurPackage
from flagman.nvchecker import (
    GITHUB_TOKEN_ENV,
    NVCHECKER_CONFIG_NAME,
    NvcheckerRateLimitError,
    run_nvchecker,
)
from flagman.version import is_outdated

logger = logging.getLogger(__name__)

SKIPPED_PACKAGE_SUFFIXES = (
    "-bzr",
    "-cvs",
    "-darcs",
    "-fossil",
    "-git",
    "-hg",
    "-svn",
)


def skipped_package_suffix(package_name: str) -> str | None:
    """Return the VCS suffix of a package name, if any."""
    lowered = package_name.lower()
    for suffix in SKIPPED_PACKAGE_SUFFIXES:
        if lowered.endswith(suffix):
            return suffix
    return None


class CheckStatus(StrEnum):
    """Outcome of checking a single package."""

    EXCLUDED = "excluded"
    SKIPPED = "skipped"
    NOT_FOUND = "not_found"
    ALREADY_FLAGGED = "already_flagged"
    MISSING_NVCHECKER_CONFIG = "missing_nvchecker_config"
    UP_TO_DATE = "up_to_date"
    FLAGGED = "flagged"
    WOULD_FLAG = "would_flag"
    RATE_LIMITED = "rate_limited"
    ERROR = "error"


@dataclass(frozen=True)
class CheckOutcome:
    """Result of checking one package."""

    package: str
    status: CheckStatus
    package_version: str | None = None
    upstream_version: str | None = None


def _flag_comment(package_version: str, upstream_version: str) -> str:
    """Build the comment submitted when flagging a package out-of-date."""
    return (
        f"Flagged by flagman: upstream version {upstream_version} "
        f"is newer than packaged version {package_version}."
    )


def check_package(
    package_name: str,
    package: AurPackage,
    client: AurClient,
    *,
    dry_run: bool = False,
) -> CheckOutcome:
    """Check one AUR package and flag it when it is out-of-date."""
    logger.info("Checking %s.", package_name)

    for candidate in (package_name, package.package_base):
        suffix = skipped_package_suffix(candidate)
        if suffix is not None:
            logger.info("Package %s has a VCS suffix (%s). Skipping.", candidate, suffix)
            return CheckOutcome(package=package_name, status=CheckStatus.SKIPPED)

    if package.is_flagged:
        logger.info("Package is already flagged. Skipping.")
        return CheckOutcome(package=package_name, status=CheckStatus.ALREADY_FLAGGED)

    logger.info("Package version: %s", package.version)

    try:
        with tempfile.TemporaryDirectory(prefix="flagman-") as temp_dir:
            repository_path = Path(temp_dir) / "repository"
            client.fetch_repository(package.package_base, repository_path)

            config_path = repository_path / NVCHECKER_CONFIG_NAME
            if not config_path.is_file():
                logger.info("No %s found. Skipping.", NVCHECKER_CONFIG_NAME)
                return CheckOutcome(
                    package=package_name,
                    status=CheckStatus.MISSING_NVCHECKER_CONFIG,
                    package_version=package.version,
                )

            upstream_version = run_nvchecker(config_path, package_name, package.package_base)
    except NvcheckerRateLimitError as exc:
        logger.warning(
            "Version check rate limited; skipping. Set %s for a higher GitHub API limit: %s",
            GITHUB_TOKEN_ENV,
            exc,
        )
        return CheckOutcome(
            package=package_name,
            status=CheckStatus.RATE_LIMITED,
            package_version=package.version,
        )
    except Exception as exc:  # noqa: BLE001 - failed checks must never flag a package
        logger.error("Version check failed: %s", exc)
        return CheckOutcome(
            package=package_name,
            status=CheckStatus.ERROR,
            package_version=package.version,
        )

    logger.info("Upstream version: %s", upstream_version)

    try:
        outdated = is_outdated(upstream_version, package.version)
    except ValueError as exc:
        logger.error("Version comparison failed: %s", exc)
        return CheckOutcome(
            package=package_name,
            status=CheckStatus.ERROR,
            package_version=package.version,
            upstream_version=upstream_version,
        )

    if outdated:
        if dry_run:
            logger.info("Result: Would flag as out-of-date.")
            return CheckOutcome(
                package=package_name,
                status=CheckStatus.WOULD_FLAG,
                package_version=package.version,
                upstream_version=upstream_version,
            )

        try:
            client.flag_package(
                package.package_base,
                _flag_comment(package.version, upstream_version),
            )
        except Exception as exc:  # noqa: BLE001 - flag failures must be reported, not crash
            logger.error("Flagging failed: %s", exc)
            return CheckOutcome(
                package=package_name,
                status=CheckStatus.ERROR,
                package_version=package.version,
                upstream_version=upstream_version,
            )

        logger.info("Result: Flagged as out-of-date.")
        return CheckOutcome(
            package=package_name,
            status=CheckStatus.FLAGGED,
            package_version=package.version,
            upstream_version=upstream_version,
        )

    logger.info("Result: Up to date.")
    return CheckOutcome(
        package=package_name,
        status=CheckStatus.UP_TO_DATE,
        package_version=package.version,
        upstream_version=upstream_version,
    )


def run_checks(
    packages: Sequence[str],
    exclusions: set[str],
    client: AurClient,
    *,
    dry_run: bool = False,
) -> list[CheckOutcome]:
    """Check all configured packages, skipping excluded ones before any AUR access."""
    outcomes: dict[str, CheckOutcome] = {}
    pending: list[str] = []
    flagged_bases: set[str] = set()

    for package_name in packages:
        if package_name in exclusions:
            logger.info("Package %s is excluded. Skipping.", package_name)
            outcomes[package_name] = CheckOutcome(
                package=package_name,
                status=CheckStatus.EXCLUDED,
            )
        elif (suffix := skipped_package_suffix(package_name)) is not None:
            logger.info("Package %s has a VCS suffix (%s). Skipping.", package_name, suffix)
            outcomes[package_name] = CheckOutcome(
                package=package_name,
                status=CheckStatus.SKIPPED,
            )
        else:
            pending.append(package_name)

    if pending:
        package_info = client.fetch_package_info(pending)
        for package_name in pending:
            package = package_info.get(package_name)
            if package is None:
                logger.warning("Package %s was not found in the AUR. Skipping.", package_name)
                outcomes[package_name] = CheckOutcome(
                    package=package_name,
                    status=CheckStatus.NOT_FOUND,
                )
            elif not dry_run and package.package_base in flagged_bases:
                logger.info(
                    "Package base %s was already flagged in this run. Skipping.",
                    package.package_base,
                )
                outcomes[package_name] = CheckOutcome(
                    package=package_name,
                    status=CheckStatus.ALREADY_FLAGGED,
                    package_version=package.version,
                )
            else:
                outcome = check_package(package_name, package, client, dry_run=dry_run)
                if outcome.status in {CheckStatus.FLAGGED, CheckStatus.ALREADY_FLAGGED}:
                    flagged_bases.add(package.package_base)
                outcomes[package_name] = outcome

    return [outcomes[package_name] for package_name in packages]
