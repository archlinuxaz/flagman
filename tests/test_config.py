"""Tests for repository configuration parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from flagman.config import ConfigError, load_exclusion_list, load_package_list


def test_load_package_list_ignores_comments_blanks_and_duplicates(tmp_path: Path) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text(
        "# comment\n\n  example-package  \n# another comment\nanother-package\nexample-package\n",
        encoding="utf-8",
    )

    assert load_package_list(packages_file) == ["example-package", "another-package"]


def test_load_exclusion_list(tmp_path: Path) -> None:
    exceptions_file = tmp_path / "exceptions.txt"
    exceptions_file.write_text("# skip these\n\nexample-package\nother-package\n", encoding="utf-8")

    assert load_exclusion_list(exceptions_file) == {"example-package", "other-package"}


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Failed to read"):
        load_package_list(tmp_path / "missing.txt")


def test_unreadable_path_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Failed to read"):
        load_package_list(tmp_path)


def test_empty_package_list(tmp_path: Path) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text("# only comments\n\n   \n", encoding="utf-8")

    assert load_package_list(packages_file) == []


def test_invalid_entry_raises_config_error(tmp_path: Path) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text("valid-package\ninvalid package\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid package name"):
        load_package_list(packages_file)


@pytest.mark.parametrize(
    "invalid_name",
    ["../evil", "package/name", "bad$name", "semi;colon", "package#comment", "name="],
)
def test_invalid_package_characters_are_rejected(tmp_path: Path, invalid_name: str) -> None:
    packages_file = tmp_path / "packages.txt"
    packages_file.write_text(f"valid-package\n{invalid_name}\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"packages\.txt:2: invalid package name"):
        load_package_list(packages_file)


def test_invalid_exclusion_entry_is_rejected(tmp_path: Path) -> None:
    exceptions_file = tmp_path / "exceptions.txt"
    exceptions_file.write_text("valid-package\n../evil\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="invalid package name"):
        load_exclusion_list(exceptions_file)
