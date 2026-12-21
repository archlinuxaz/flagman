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
        "fetch_owned_packages",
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


def test_reusable_workflow_has_safe_configuration() -> None:
    workflow_path = Path(__file__).resolve().parents[1] / ".github/workflows/flagman.yml"
    workflow = workflow_path.read_text(encoding="utf-8")

    assert "workflow_call:" in workflow
    assert "schedule:" not in workflow
    assert "dry-run:" in workflow
    assert "type: boolean" in workflow
    assert "default: false" in workflow
    assert "repository: ${{ github.repository }}" in workflow
    assert '--packages-file "$GITHUB_WORKSPACE/packages.txt"' in workflow
    assert workflow.count("persist-credentials: false") == 2


def test_reusable_workflow_passes_username_to_dry_run_but_not_password() -> None:
    workflow_path = Path(__file__).resolve().parents[1] / ".github/workflows/flagman.yml"
    workflow = workflow_path.read_text(encoding="utf-8")

    dry_run_step = workflow.split("- name: Run flagman (dry run)", 1)[1].split(
        "- name: Run flagman\n", 1
    )[0]

    assert "AUR_USERNAME: ${{ secrets.AUR_USERNAME }}" in dry_run_step
    assert "AUR_PASSWORD" not in dry_run_step
    assert workflow.count("AUR_USERNAME: ${{ secrets.AUR_USERNAME }}") == 2
    assert workflow.count("AUR_PASSWORD: ${{ secrets.AUR_PASSWORD }}") == 1
