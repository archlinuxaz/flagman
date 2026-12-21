"""Interactions with the Arch User Repository.

The client reads package metadata through the RPC interface, clones public
package repositories over HTTPS, authenticates through the AUR web interface,
and flags package bases out-of-date. No other write operations are implemented.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flagman import __version__

AUR_BASE_URL = "https://aur.archlinux.org"
AUR_RPC_INFO_URL = f"{AUR_BASE_URL}/rpc/v5/info"
AUR_RPC_SEARCH_URL = f"{AUR_BASE_URL}/rpc/v5/search"
AUR_LOGIN_URL = f"{AUR_BASE_URL}/login"
AUR_FLAG_URL_TEMPLATE = AUR_BASE_URL + "/pkgbase/{package_base}/flag"
USER_AGENT = f"flagman/{__version__}"
RPC_TIMEOUT_SECONDS = 30.0
GIT_TIMEOUT_SECONDS = 120.0
RPC_BATCH_SIZE = 50

_PACKAGE_BASE_PATTERN = re.compile(r"^[A-Za-z0-9@._+-]+$")
_MAINTAINER_PATTERN = re.compile(r"^[A-Za-z0-9@._+-]+$")


class AurError(Exception):
    """Raised when an AUR operation fails."""


@dataclass(frozen=True)
class AurPackage:
    """The subset of AUR RPC package metadata needed by flagman."""

    name: str
    package_base: str
    version: str
    out_of_date: int | None

    @property
    def is_flagged(self) -> bool:
        """Return whether the package has an out-of-date timestamp."""
        return self.out_of_date is not None


def _parse_package(payload: Any) -> AurPackage:
    """Parse and validate one package entry from the RPC response."""
    if not isinstance(payload, dict):
        raise AurError("AUR RPC returned a malformed package entry")

    name = payload.get("Name")
    package_base = payload.get("PackageBase")
    version = payload.get("Version")
    if not all(isinstance(value, str) and value for value in (name, package_base, version)):
        raise AurError("AUR RPC package entry is missing required fields")

    out_of_date = payload.get("OutOfDate")
    if out_of_date is not None and (
        not isinstance(out_of_date, int) or isinstance(out_of_date, bool)
    ):
        raise AurError("AUR RPC package entry has an invalid OutOfDate value")

    return AurPackage(
        name=name,
        package_base=package_base,
        version=version,
        out_of_date=out_of_date,
    )


class AurClient:
    """Client for AUR RPC, Git, and flagging operations."""

    def __init__(self) -> None:
        self._opener: urllib.request.OpenerDirector | None = None

    def login(self, username: str, password: str) -> None:
        """Authenticate with the AUR web interface and keep the session cookie."""
        if not username or not password:
            raise AurError("AUR username and password are required")

        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
        body = urllib.parse.urlencode(
            {
                "user": username,
                "passwd": password,
                "next": "/",
                "referer": AUR_BASE_URL,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            AUR_LOGIN_URL,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html",
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": AUR_LOGIN_URL,
            },
            method="POST",
        )

        try:
            with opener.open(request, timeout=RPC_TIMEOUT_SECONDS) as response:
                final_url = response.geturl()
                response.read()
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
        ) as exc:
            raise AurError(f"AUR login request failed: {exc}") from exc

        final_path = urllib.parse.urlsplit(final_url).path
        if final_path == "/login" or final_path.startswith("/login/"):
            raise AurError("AUR login failed: check the username and password")

        self._opener = opener

    def flag_package(self, package_base: str, comment: str) -> None:
        """Flag an AUR package base out-of-date with the given comment."""
        if not _PACKAGE_BASE_PATTERN.fullmatch(package_base):
            raise AurError(f"Invalid AUR package base name: {package_base!r}")
        if not comment.strip():
            raise AurError("AUR flag comment must not be empty")
        if self._opener is None:
            raise AurError("AUR client is not authenticated")

        quoted_base = urllib.parse.quote(package_base, safe="")
        url = AUR_FLAG_URL_TEMPLATE.format(package_base=quoted_base)
        body = urllib.parse.urlencode({"comments": comment}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html",
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"{AUR_BASE_URL}/pkgbase/{quoted_base}",
            },
            method="POST",
        )

        try:
            with self._opener.open(request, timeout=RPC_TIMEOUT_SECONDS) as response:
                final_url = response.geturl()
                response.read()
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
        ) as exc:
            raise AurError(f"AUR flag request failed for {package_base}: {exc}") from exc

        if urllib.parse.urlsplit(final_url).path.startswith("/login"):
            raise AurError(
                f"AUR flag request for {package_base} was redirected to login; "
                "the session may have expired"
            )

    def fetch_owned_packages(self, maintainer: str) -> list[AurPackage]:
        """Fetch metadata for all AUR packages maintained by ``maintainer``."""
        if not _MAINTAINER_PATTERN.fullmatch(maintainer):
            raise AurError(f"Invalid AUR maintainer name: {maintainer!r}")

        quoted_maintainer = urllib.parse.quote(maintainer, safe="")
        url = f"{AUR_RPC_SEARCH_URL}/{quoted_maintainer}?by=maintainer"
        payload = self._request_json(url)
        if payload.get("type") != "search":
            raise AurError(f"AUR RPC returned unexpected response type: {payload.get('type')!r}")
        results = payload.get("results")
        if not isinstance(results, list):
            raise AurError("AUR RPC response is missing a results list")

        return [_parse_package(item) for item in results]

    def fetch_package_info(self, names: Sequence[str]) -> dict[str, AurPackage]:
        """Fetch package metadata for the given names via the AUR RPC v5 API."""
        packages: dict[str, AurPackage] = {}
        for start in range(0, len(names), RPC_BATCH_SIZE):
            batch = list(names[start : start + RPC_BATCH_SIZE])
            if not batch:
                continue
            for package in self._fetch_batch(batch):
                packages[package.name] = package
        return packages

    def _request_json(self, url: str) -> dict[str, Any]:
        """Perform a read-only GET request against the AUR RPC and decode the payload."""
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            method="GET",
        )

        try:
            with urllib.request.urlopen(request, timeout=RPC_TIMEOUT_SECONDS) as response:
                body = response.read()
            payload = json.loads(body.decode("utf-8"))
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            UnicodeDecodeError,
            OSError,
        ) as exc:
            raise AurError(f"AUR RPC request failed: {exc}") from exc

        if not isinstance(payload, dict):
            raise AurError("AUR RPC returned an invalid response")
        if payload.get("type") == "error":
            detail = payload.get("error", "unknown error")
            raise AurError(f"AUR RPC returned an error: {detail}")
        return payload

    def _fetch_batch(self, names: Sequence[str]) -> list[AurPackage]:
        """Request one batch of package metadata from the AUR RPC."""
        query = urllib.parse.urlencode([("arg[]", name) for name in names])
        url = f"{AUR_RPC_INFO_URL}?{query}"
        payload = self._request_json(url)
        if payload.get("type") != "multiinfo":
            raise AurError(f"AUR RPC returned unexpected response type: {payload.get('type')!r}")
        results = payload.get("results")
        if not isinstance(results, list):
            raise AurError("AUR RPC response is missing a results list")

        return [_parse_package(item) for item in results]

    def fetch_repository(self, package_base: str, destination: Path) -> None:
        """Clone an AUR package repository over unauthenticated HTTPS."""
        if not _PACKAGE_BASE_PATTERN.fullmatch(package_base):
            raise AurError(f"Invalid AUR package base name: {package_base!r}")

        repo_url = f"{AUR_BASE_URL}/{urllib.parse.quote(package_base, safe='')}.git"
        command = [
            "git",
            "-c",
            "credential.helper=",
            "clone",
            "--depth=1",
            "--single-branch",
            "--quiet",
            repo_url,
            str(destination),
        ]
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env.pop("SSH_AUTH_SOCK", None)

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=GIT_TIMEOUT_SECONDS,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise AurError(f"git clone timed out for {package_base}") from exc
        except OSError as exc:
            raise AurError(f"Failed to start git clone for {package_base}: {exc}") from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            if len(detail) > 500:
                detail = f"{detail[:500]}..."
            raise AurError(
                f"git clone failed for {package_base} (exit {result.returncode}): {detail}"
            )
