"""Parsing for repository-driven package configuration files."""

from __future__ import annotations

import re
from pathlib import Path

PACKAGES_FILE = Path("packages.txt")
EXCEPTIONS_FILE = Path("exceptions.txt")
_PACKAGE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9@._+-]+$")


class ConfigError(Exception):
    """Raised when a configuration file cannot be read or is invalid."""


def _read_lines(path: Path) -> list[str]:
    """Read non-empty, non-comment entries from a configuration file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Failed to read {path}: {exc}") from exc

    entries: list[str] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if not _PACKAGE_NAME_PATTERN.fullmatch(line):
            raise ConfigError(f"{path}:{line_number}: invalid package name {line!r}")
        entries.append(line)
    return entries


def load_package_list(path: Path = PACKAGES_FILE) -> list[str]:
    """Load package names from ``path``, preserving order and removing duplicates."""
    packages: list[str] = []
    seen: set[str] = set()
    for name in _read_lines(path):
        if name not in seen:
            seen.add(name)
            packages.append(name)
    return packages


def load_exclusion_list(path: Path = EXCEPTIONS_FILE) -> set[str]:
    """Load excluded package names from ``path``."""
    return set(_read_lines(path))
