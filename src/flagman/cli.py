"""Command-line entry point for flagman."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from flagman import __version__
from flagman.aur import AurClient, AurError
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
        help="path to the package list file (default: packages.txt)",
    )
    parser.add_argument(
        "--exceptions-file",
        type=Path,
        default=EXCEPTIONS_FILE,
        help="path to the exclusion list file (default: exceptions.txt if present)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def _authenticate(client: AurClient) -> bool:
    """Log the client into the AUR using credentials from the environment."""
    username = os.environ.get(AUR_USERNAME_ENV, "")
    password = os.environ.get(AUR_PASSWORD_ENV, "")
    if not username or not password:
        logger.error(
            "AUR credentials are required: set %s and %s, or use --dry-run.",
            AUR_USERNAME_ENV,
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


def main(argv: Sequence[str] | None = None) -> int:
    """Run flagman and return a process exit code."""
    args = parse_args(argv)
    configure_logging()
    logger.info("Starting flagman.")
    if args.dry_run:
        logger.info("Dry run: no packages will be flagged.")

    try:
        packages = load_package_list(args.packages_file)
        if args.exceptions_file.exists():
            exclusions = load_exclusion_list(args.exceptions_file)
        else:
            exclusions = set()
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    if not packages:
        logger.warning("No packages configured in %s. Nothing to do.", args.packages_file)
        logger.info("flagman finished.")
        return 0

    logger.info("Loaded %d packages.", len(packages))

    client = AurClient()
    if not args.dry_run and not _authenticate(client):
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
