"""Safety invariants for AUR interactions."""

from __future__ import annotations

from pathlib import Path

import flagman
from flagman.aur import AurClient

FORBIDDEN_SOURCE_FRAGMENTS = (
    "git push",
    "push origin",
    "ssh://",
    "git+ssh",
    "os.system",
    "shell=true",
    "subprocess.call(",
    "subprocess.check_call(",
    "subprocess.check_output(",
    "subprocess.popen(",
)


def test_aur_client_exposes_expected_operations() -> None:
    public_methods = {
        name
        for name in dir(AurClient)
        if not name.startswith("_") and callable(getattr(AurClient, name))
    }
    assert public_methods == {
        "fetch_package_info",
        "fetch_repository",
        "flag_package",
        "login",
    }


def test_source_has_no_shell_or_git_push() -> None:
    package_dir = Path(flagman.__file__).resolve().parent
    source = "\n".join(
        path.read_text(encoding="utf-8").lower() for path in sorted(package_dir.glob("*.py"))
    )

    for fragment in FORBIDDEN_SOURCE_FRAGMENTS:
        assert fragment not in source, f"Forbidden fragment found: {fragment}"


def test_aur_source_uses_get_for_reads_and_post_only_for_login_and_flag() -> None:
    aur_source = (Path(flagman.__file__).resolve().parent / "aur.py").read_text(encoding="utf-8")

    assert aur_source.count('method="POST"') == 2
    assert 'method="GET"' in aur_source
    assert "urllib.request.urlopen" in aur_source
    assert 'AUR_LOGIN_URL = f"{AUR_BASE_URL}/login"' in aur_source
    assert '"/pkgbase/{package_base}/flag"' in aur_source
