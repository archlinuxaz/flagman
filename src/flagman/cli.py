"""Command-line entry point for flagman."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from flagman import __version__
from flagman.aur import AurClient, AurError, AurPackage
from flagman.checker import CheckStatus, run_checks
from flagman.config import (
    EXCEPTIONS_FILE,
    PACKAGES_FILE,
    ConfigError,
    load_exclusion_list,
    load_package_list,
)

logger = logging.getLogger("flagman")

AUR_USERNAME_ENV = "AUR_USERNAME"
AUR_PASSWORD_ENV = "AUR_PASSWORD"


def configure_logging() -> None:
    """Configure simple, readable logging for CLI execution."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)-5s %(message)s",
        stream=sys.stdout,
        force=True,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="flagman",
        description="Monitor AUR packages and flag out-of-date package bases.",
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="report packages that would be flagged without changing the AUR",
    )
    parser.add_argument(
        "--packages-file",
        type=Path,
        default=PACKAGES_FILE,
        help="path to the additional package list file (default: packages.txt if present)",
    )
    parser.add_argument(
        "--exceptions-file",
        type=Path,
        default=EXCEPTIONS_FILE,
        help="path to the exclusion list file (default: exceptions.txt if present)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def _authenticate(client: AurClient, username: str) -> bool:
    """Log the client into the AUR using credentials from the environment."""
    password = os.environ.get(AUR_PASSWORD_ENV, "")
    if not password:
        logger.error(
            "AUR password is required for live runs: set %s, or use --dry-run.",
            AUR_PASSWORD_ENV,
        )
        return False

    try:
        client.login(username, password)
    except AurError as exc:
        logger.error("AUR login failed: %s", exc)
        return False

    logger.info("Authenticated with the AUR.")
    return True


def _get_username() -> str | None:
    """Read the AUR username used to discover owned packages."""
    username = os.environ.get(AUR_USERNAME_ENV, "")
    if not username:
        logger.error(
            "AUR username is required to discover owned packages: set %s.",
            AUR_USERNAME_ENV,
        )
        return None
    return username


def _load_additional_packages(path: Path) -> list[str]:
    """Load optional additional packages from ``path``."""
    if not path.exists():
        logger.info("Package list %s not found; no additional packages loaded.", path)
        return []
    return load_package_list(path)


def _merge_packages(owned: Sequence[AurPackage], additional: Sequence[str]) -> list[str]:
    """Combine sorted owned package names with additional names, removing duplicates."""
    packages = sorted({package.name for package in owned})
    seen = set(packages)
    for package_name in additional:
        if package_name not in seen:
            seen.add(package_name)
            packages.append(package_name)
    return packages


def main(argv: Sequence[str] | None = None) -> int:
    """Run flagman and return a process exit code."""
    args = parse_args(argv)
    configure_logging()
    logger.info("Starting flagman.")
    if args.dry_run:
        logger.info("Dry run: no packages will be flagged.")

    try:
        additional_packages = _load_additional_packages(args.packages_file)
        if args.exceptions_file.exists():
            exclusions = load_exclusion_list(args.exceptions_file)
        else:
            exclusions = set()
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    username = _get_username()
    if username is None:
        logger.info("flagman finished.")
        return 1

    client = AurClient()
    try:
        owned_packages = client.fetch_owned_packages(username)
    except AurError as exc:
        logger.error("AUR request failed: %s", exc)
        logger.info("flagman finished.")
        return 1

    owned_names = {package.name for package in owned_packages}
    packages = _merge_packages(owned_packages, additional_packages)
    if not packages:
        logger.warning("No packages configured or owned. Nothing to do.")
        logger.info("flagman finished.")
        return 0

    logger.info(
        "Loaded %d packages: %d owned, %d additional.",
        len(packages),
        len(owned_names),
        len(packages) - len(owned_names),
    )

    if not args.dry_run and not _authenticate(client, username):
        logger.info("flagman finished.")
        return 1

    try:
        outcomes = run_checks(packages, exclusions, client, dry_run=args.dry_run)
    except AurError as exc:
        logger.error("AUR request failed: %s", exc)
        logger.info("flagman finished.")
        return 1

    has_errors = any(outcome.status is CheckStatus.ERROR for outcome in outcomes)
    logger.info("flagman finished.")
    return 1 if has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
