"""Arch Linux (libalpm) version comparison.

The comparison algorithm mirrors pacman's ``alpm_pkg_vercmp`` so that AUR
package versions are compared consistently with Arch tooling.
"""

from __future__ import annotations


def _is_digit(char: str) -> bool:
    """Return whether ``char`` is an ASCII digit."""
    return "0" <= char <= "9"


def _is_alpha(char: str) -> bool:
    """Return whether ``char`` is an ASCII letter."""
    return ("a" <= char <= "z") or ("A" <= char <= "Z")


def _is_alnum(char: str) -> bool:
    """Return whether ``char`` is an ASCII letter or digit."""
    return _is_digit(char) or _is_alpha(char)


def _parse_evr(evr: str) -> tuple[str, str, str | None]:
    """Split an ``[epoch:]version[-release]`` string into its components."""
    index = 0
    while index < len(evr) and _is_digit(evr[index]):
        index += 1

    if index < len(evr) and evr[index] == ":":
        epoch = evr[:index] or "0"
        rest = evr[index + 1 :]
    else:
        epoch = "0"
        rest = evr

    release_index = rest.rfind("-")
    if release_index != -1:
        return epoch, rest[:release_index], rest[release_index + 1 :]
    return epoch, rest, None


def _rpmvercmp(first: str, second: str) -> int:
    """Compare version segments using libalpm's rpmvercmp semantics."""
    if first == second:
        return 0

    first_length = len(first)
    second_length = len(second)
    index_first = 0
    index_second = 0
    previous_first = 0
    previous_second = 0

    while index_first < first_length and index_second < second_length:
        while index_first < first_length and not _is_alnum(first[index_first]):
            index_first += 1
        while index_second < second_length and not _is_alnum(second[index_second]):
            index_second += 1

        if index_first >= first_length or index_second >= second_length:
            break

        separator_first = index_first - previous_first
        separator_second = index_second - previous_second
        if separator_first != separator_second:
            return -1 if separator_first < separator_second else 1

        segment_start_first = index_first
        segment_start_second = index_second

        if _is_digit(first[segment_start_first]):
            while index_first < first_length and _is_digit(first[index_first]):
                index_first += 1
            while index_second < second_length and _is_digit(second[index_second]):
                index_second += 1
            is_numeric = True
        else:
            while index_first < first_length and _is_alpha(first[index_first]):
                index_first += 1
            while index_second < second_length and _is_alpha(second[index_second]):
                index_second += 1
            is_numeric = False

        segment_first = first[segment_start_first:index_first]
        segment_second = second[segment_start_second:index_second]

        if not segment_second:
            return 1 if is_numeric else -1

        if is_numeric:
            stripped_first = segment_first.lstrip("0")
            stripped_second = segment_second.lstrip("0")
            if len(stripped_first) != len(stripped_second):
                return 1 if len(stripped_first) > len(stripped_second) else -1
            if stripped_first != stripped_second:
                return 1 if stripped_first > stripped_second else -1
        elif segment_first != segment_second:
            return 1 if segment_first > segment_second else -1

        previous_first = index_first
        previous_second = index_second

    if index_first >= first_length and index_second >= second_length:
        return 0

    remaining_first = first[index_first] if index_first < first_length else ""
    remaining_second = second[index_second] if index_second < second_length else ""

    if (not remaining_first and not _is_alpha(remaining_second)) or _is_alpha(remaining_first):
        return -1
    return 1


def compare_versions(first: str, second: str) -> int:
    """Compare two Arch versions, returning -1, 0 or 1."""
    epoch_first, version_first, release_first = _parse_evr(first)
    epoch_second, version_second, release_second = _parse_evr(second)

    result = _rpmvercmp(epoch_first, epoch_second)
    if result == 0:
        result = _rpmvercmp(version_first, version_second)
        if result == 0 and release_first is not None and release_second is not None:
            result = _rpmvercmp(release_first, release_second)
    return result


def extract_pkgver(package_version: str) -> str:
    """Extract the pkgver portion from an AUR ``[epoch:]pkgver-pkgrel`` value."""
    _, pkgver, _ = _parse_evr(package_version.strip())
    if not pkgver:
        raise ValueError("Package version has an empty pkgver")
    return pkgver


def is_outdated(upstream_version: str, package_version: str) -> bool:
    """Return True only when the upstream version is newer than the AUR pkgver."""
    upstream = upstream_version.strip()
    if not upstream:
        raise ValueError("Upstream version is empty")
    pkgver = extract_pkgver(package_version)
    return compare_versions(upstream, pkgver) > 0
