"""Tests for AUR interactions."""

from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import flagman.aur as aur
from flagman.aur import AurClient, AurError, AurPackage


class FakeResponse:
    def __init__(self, payload: object = b"", url: str = "") -> None:
        self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self._url = url

    def read(self) -> bytes:
        return self._body

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class FakeOpener:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = responses
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
        self.requests.append((request, timeout))
        return self.responses.pop(0)


def make_payload(results: list[dict[str, object]]) -> dict[str, object]:
    return {
        "version": 5,
        "type": "multiinfo",
        "resultcount": len(results),
        "results": results,
    }


def make_search_payload(results: list[dict[str, object]]) -> dict[str, object]:
    return {
        "version": 5,
        "type": "search",
        "resultcount": len(results),
        "results": results,
    }


def test_fetch_package_info_uses_read_only_rpc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        requests.append(request)
        assert timeout > 0
        return FakeResponse(
            make_payload(
                [
                    {
                        "Name": "example-package",
                        "PackageBase": "example-package",
                        "Version": "1.2.0-1",
                        "OutOfDate": None,
                    },
                    {
                        "Name": "split-package",
                        "PackageBase": "base-package",
                        "Version": "2.0-1",
                        "OutOfDate": 1700000000,
                    },
                ]
            )
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    packages = AurClient().fetch_package_info(["example-package", "split-package"])

    assert len(requests) == 1
    request = requests[0]
    assert request.get_method() == "GET"
    assert request.full_url.startswith(aur.AUR_RPC_INFO_URL + "?")
    assert "arg%5B%5D=example-package" in request.full_url
    assert "arg%5B%5D=split-package" in request.full_url
    assert request.get_header("User-agent") == aur.USER_AGENT

    assert packages["example-package"] == AurPackage(
        name="example-package",
        package_base="example-package",
        version="1.2.0-1",
        out_of_date=None,
    )
    assert not packages["example-package"].is_flagged
    assert packages["split-package"].package_base == "base-package"
    assert packages["split-package"].is_flagged


def test_fetch_package_info_batches_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        seen_urls.append(request.full_url)
        return FakeResponse(make_payload([]))

    monkeypatch.setattr(aur, "RPC_BATCH_SIZE", 2)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert AurClient().fetch_package_info(["one", "two", "three"]) == {}
    assert len(seen_urls) == 2


def test_fetch_package_info_reports_rpc_error(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "version": 5,
        "type": "error",
        "resultcount": 0,
        "results": [],
        "error": "Incorrect by field specified.",
    }
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(payload),
    )

    with pytest.raises(AurError, match="Incorrect by field specified"):
        AurClient().fetch_package_info(["example-package"])


def test_fetch_package_info_reports_malformed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(make_payload([{"Name": "incomplete"}])),
    )

    with pytest.raises(AurError, match="missing required fields"):
        AurClient().fetch_package_info(["example-package"])


def test_fetch_package_info_wraps_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(request: urllib.request.Request, timeout: float) -> FakeResponse:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", fail)

    with pytest.raises(AurError, match="request failed"):
        AurClient().fetch_package_info(["example-package"])


def test_fetch_owned_packages_uses_maintainer_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        requests.append(request)
        assert timeout > 0
        return FakeResponse(
            make_search_payload(
                [
                    {
                        "Name": "owned-package",
                        "PackageBase": "owned-package",
                        "Version": "1.0-1",
                        "OutOfDate": None,
                    },
                    {
                        "Name": "split-package",
                        "PackageBase": "owned-base",
                        "Version": "2.0-1",
                        "OutOfDate": 1700000000,
                    },
                ]
            )
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    packages = AurClient().fetch_owned_packages("alice")

    assert len(requests) == 1
    request = requests[0]
    assert request.get_method() == "GET"
    assert request.full_url == f"{aur.AUR_RPC_SEARCH_URL}/alice?by=maintainer"
    assert request.get_header("User-agent") == aur.USER_AGENT
    assert request.get_header("Accept") == "application/json"

    assert packages == [
        AurPackage(
            name="owned-package",
            package_base="owned-package",
            version="1.0-1",
            out_of_date=None,
        ),
        AurPackage(
            name="split-package",
            package_base="owned-base",
            version="2.0-1",
            out_of_date=1700000000,
        ),
    ]


def test_fetch_owned_packages_returns_empty_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(make_search_payload([])),
    )

    assert AurClient().fetch_owned_packages("alice") == []


def test_fetch_owned_packages_rejects_invalid_maintainer() -> None:
    with pytest.raises(AurError, match="Invalid AUR maintainer name"):
        AurClient().fetch_owned_packages("../evil")


def test_fetch_owned_packages_quotes_maintainer_in_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        seen_urls.append(request.full_url)
        return FakeResponse(make_search_payload([]))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    AurClient().fetch_owned_packages("user+name")

    assert seen_urls == [f"{aur.AUR_RPC_SEARCH_URL}/user%2Bname?by=maintainer"]


def test_fetch_owned_packages_reports_rpc_error(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "version": 5,
        "type": "error",
        "resultcount": 0,
        "results": [],
        "error": "Incorrect by field specified.",
    }
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(payload),
    )

    with pytest.raises(AurError, match="Incorrect by field specified"):
        AurClient().fetch_owned_packages("alice")


def test_fetch_owned_packages_reports_unexpected_response_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(make_payload([])),
    )

    with pytest.raises(AurError, match="unexpected response type"):
        AurClient().fetch_owned_packages("alice")


def test_fetch_owned_packages_reports_malformed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(make_search_payload([{"Name": "incomplete"}])),
    )

    with pytest.raises(AurError, match="missing required fields"):
        AurClient().fetch_owned_packages("alice")


def test_fetch_owned_packages_wraps_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(request: urllib.request.Request, timeout: float) -> FakeResponse:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", fail)

    with pytest.raises(AurError, match="request failed"):
        AurClient().fetch_owned_packages("alice")


def test_fetch_repository_clones_over_https_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    monkeypatch.setattr(subprocess, "run", fake_run)

    destination = tmp_path / "repository"
    AurClient().fetch_repository("example-package", destination)

    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == [
        "git",
        "-c",
        "credential.helper=",
        "clone",
        "--depth=1",
        "--single-branch",
        "--quiet",
        "https://aur.archlinux.org/example-package.git",
        str(destination),
    ]
    assert "push" not in command
    assert not kwargs.get("shell", False)
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"  # type: ignore[index]
    assert "SSH_AUTH_SOCK" not in kwargs["env"]  # type: ignore[operator]
    assert kwargs["timeout"] > 0


def test_fetch_repository_rejects_unsafe_package_base(tmp_path: Path) -> None:
    with pytest.raises(AurError, match="Invalid AUR package base"):
        AurClient().fetch_repository("../evil", tmp_path / "repository")


def test_fetch_repository_reports_git_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 128, stdout="", stderr="not found")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(AurError, match="git clone failed"):
        AurClient().fetch_repository("missing-package", tmp_path / "repository")


def test_fetch_repository_reports_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, 120)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(AurError, match="timed out"):
        AurClient().fetch_repository("slow-package", tmp_path / "repository")


def test_login_posts_credentials_to_aur(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = FakeOpener([FakeResponse(url="https://aur.archlinux.org/")])
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)

    client = AurClient()
    client.login("alice", "secret")

    assert len(opener.requests) == 1
    request, timeout = opener.requests[0]
    assert timeout > 0
    assert request.get_method() == "POST"
    assert request.full_url == aur.AUR_LOGIN_URL
    assert request.get_header("Referer") == aur.AUR_LOGIN_URL
    body = request.data.decode("utf-8")  # type: ignore[union-attr]
    assert "user=alice" in body
    assert "passwd=secret" in body
    assert "next=%2F" in body


def test_login_reports_bad_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = FakeOpener(
        [FakeResponse(b"bad credentials", url="https://aur.archlinux.org/login?next=/")]
    )
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)

    with pytest.raises(AurError, match="login failed"):
        AurClient().login("alice", "wrong")


def test_login_reports_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingOpener:
        def open(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
            raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: FailingOpener())

    with pytest.raises(AurError, match="login request failed"):
        AurClient().login("alice", "secret")


def test_flag_package_requires_authentication() -> None:
    with pytest.raises(AurError, match="not authenticated"):
        AurClient().flag_package("example-package", "New upstream release.")


def test_flag_package_posts_comment_to_pkgbase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = FakeOpener(
        [
            FakeResponse(url="https://aur.archlinux.org/"),
            FakeResponse(url="https://aur.archlinux.org/packages/example-package"),
        ]
    )
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)

    client = AurClient()
    client.login("alice", "secret")
    client.flag_package("example-package", "Upstream released 1.3.0.")

    assert len(opener.requests) == 2
    request, timeout = opener.requests[1]
    assert timeout > 0
    assert request.get_method() == "POST"
    assert request.full_url == "https://aur.archlinux.org/pkgbase/example-package/flag"
    assert request.get_header("Referer") == "https://aur.archlinux.org/pkgbase/example-package"
    body = request.data.decode("utf-8")  # type: ignore[union-attr]
    assert "comments=Upstream+released+1.3.0." in body


def test_flag_package_rejects_unsafe_package_base() -> None:
    client = AurClient()
    client._opener = FakeOpener([])  # type: ignore[assignment]

    with pytest.raises(AurError, match="Invalid AUR package base"):
        client.flag_package("../evil", "New upstream release.")


def test_flag_package_rejects_empty_comment() -> None:
    client = AurClient()
    client._opener = FakeOpener([])  # type: ignore[assignment]

    with pytest.raises(AurError, match="must not be empty"):
        client.flag_package("example-package", "   ")


def test_flag_package_reports_expired_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = FakeOpener(
        [
            FakeResponse(url="https://aur.archlinux.org/"),
            FakeResponse(url="https://aur.archlinux.org/login?next=/pkgbase/example-package/flag"),
        ]
    )
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)

    client = AurClient()
    client.login("alice", "secret")

    with pytest.raises(AurError, match="session may have expired"):
        client.flag_package("example-package", "New upstream release.")


def test_flag_package_reports_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingOpener:
        def __init__(self) -> None:
            self.calls = 0

        def open(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
            self.calls += 1
            if self.calls == 1:
                return FakeResponse(url="https://aur.archlinux.org/")
            raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: FailingOpener())

    client = AurClient()
    client.login("alice", "secret")

    with pytest.raises(AurError, match="flag request failed"):
        client.flag_package("example-package", "New upstream release.")
