"""Tests for Arch Linux version comparison."""

from __future__ import annotations

import pytest

from flagman.version import compare_versions, extract_pkgver, is_outdated


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("1.2.0", "1.2.0", 0),
        ("1.3.0", "1.2.0", 1),
        ("1.2.0", "1.3.0", -1),
        ("1.0-1", "1.0-2", -1),
        ("1.0-2", "1.0-1", 1),
        ("1.0-1", "1.0-1", 0),
        ("1.01", "1.1", 0),
        ("1.0a", "1.0b", -1),
        ("1.0", "1.0a", 1),
        ("1.0a", "1.0", -1),
        ("1.0.0", "1.0", 1),
        ("1.0", "1.0.0", -1),
        ("1:1.0", "2.0", 1),
        ("2.0", "1:1.0", -1),
        ("0:1.0", "1.0", 0),
        ("1.0", "1.0-1", 0),
        ("1.0-1", "1.0", 0),
        ("1.0.a", "1.0a", 1),
        ("1.0_1", "1.0.1", 0),
        ("1.0+git", "1.0", 1),
        ("1.0-rc1", "1.0", 0),
        ("1.0rc1", "1.0", -1),
        ("1.0", "", 1),
        ("", "1.0", -1),
        ("", "", 0),
    ],
)
def test_compare_versions(first: str, second: str, expected: int) -> None:
    assert compare_versions(first, second) == expected


@pytest.mark.parametrize(
    ("upstream", "package_version", "expected"),
    [
        ("1.3.0", "1.2.0-1", True),
        ("1.2.0", "1.2.0-1", False),
        ("1.1.0", "1.2.0-1", False),
        ("1.2.0.1", "1.2.0-1", True),
        ("1.3.0", "1:1.2.0-1", True),
        ("1.1.0", "1:1.2.0-1", False),
        ("2.0", "2.0-10", False),
        ("2.0.1", "2.0-10", True),
        ("1.0.0", "1.0.0rc1-1", True),
    ],
)
def test_is_outdated(upstream: str, package_version: str, expected: bool) -> None:
    assert is_outdated(upstream, package_version) is expected


@pytest.mark.parametrize(
    ("package_version", "expected"),
    [
        ("1.2.0-1", "1.2.0"),
        ("1:1.2.0-1", "1.2.0"),
        ("1.2.0", "1.2.0"),
        ("1.2.0-1.1", "1.2.0"),
    ],
)
def test_extract_pkgver(package_version: str, expected: str) -> None:
    assert extract_pkgver(package_version) == expected


def test_is_outdated_rejects_empty_versions() -> None:
    with pytest.raises(ValueError):
        is_outdated("", "1.2.0-1")
    with pytest.raises(ValueError):
        is_outdated("1.2.0", "")
