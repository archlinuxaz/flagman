"""Safe execution and parsing of nvchecker for AUR package repositories."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

NVCHECKER_CONFIG_NAME = ".nvchecker.toml"
NVCHECKER_TIMEOUT_SECONDS = 180.0
GITHUB_TOKEN_ENV = "GITHUB_TOKEN"
_REMOVED_CONFIG_KEYS = frozenset({"oldver", "newver", "keyfile"})
_BARE_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_RATE_LIMIT_PATTERN = re.compile(
    r"rate[\s_-]*limit|HTTPError\(429\b|too many requests",
    re.IGNORECASE,
)


class NvcheckerError(Exception):
    """Raised when an nvchecker configuration or execution fails."""


class NvcheckerRateLimitError(NvcheckerError):
    """Raised when nvchecker reports an upstream API rate limit."""


def load_nvchecker_config(config_path: Path) -> dict[str, Any]:
    """Load and parse an nvchecker TOML configuration file."""
    try:
        with config_path.open("rb") as handle:
            config = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise NvcheckerError(f"Failed to parse {config_path}: {exc}") from exc
    if not isinstance(config, dict):
        raise NvcheckerError(f"Invalid nvchecker configuration in {config_path}")
    return config


def select_entry_name(config: dict[str, Any], package_name: str, package_base: str) -> str:
    """Choose the nvchecker entry that belongs to the package being checked."""
    entries = {
        key: value
        for key, value in config.items()
        if key != "__config__" and isinstance(value, dict)
    }
    for candidate in (package_name, package_base):
        if candidate in entries:
            return candidate
    if len(entries) == 1:
        return next(iter(entries))
    raise NvcheckerError(
        f"Cannot determine nvchecker entry for package {package_name!r} "
        f"(found {len(entries)} entries)"
    )


def _format_key(key: str) -> str:
    """Format a TOML key, quoting it when it is not a bare key."""
    if _BARE_KEY_PATTERN.fullmatch(key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _format_value(value: Any) -> str:
    """Format a supported TOML scalar or array value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise NvcheckerError("Non-finite float in nvchecker configuration")
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_format_value(item) for item in value) + "]"
    raise NvcheckerError(f"Unsupported value type in nvchecker configuration: {type(value)}")


def _dump_toml(data: dict[str, Any]) -> str:
    """Serialize a parsed nvchecker configuration back to TOML."""
    lines: list[str] = []

    top_level_scalars = [(key, value) for key, value in data.items() if not isinstance(value, dict)]
    for key, value in top_level_scalars:
        lines.append(f"{_format_key(key)} = {_format_value(value)}")
    if top_level_scalars:
        lines.append("")

    def emit_table(path: list[str], table: dict[str, Any]) -> None:
        scalars = [(key, value) for key, value in table.items() if not isinstance(value, dict)]
        subtables = [(key, value) for key, value in table.items() if isinstance(value, dict)]

        lines.append("[" + ".".join(_format_key(part) for part in path) + "]")
        for key, value in scalars:
            lines.append(f"{_format_key(key)} = {_format_value(value)}")
        lines.append("")

        for key, value in subtables:
            emit_table([*path, key], value)

    for key, value in data.items():
        if isinstance(value, dict):
            emit_table([key], value)

    return "\n".join(lines).rstrip() + "\n"


def _sanitize_config(config: dict[str, Any], entry_name: str) -> dict[str, Any]:
    """Validate an nvchecker config and remove dangerous or stateful options."""
    sanitized: dict[str, Any] = {}
    config_table = config.get("__config__")
    if config_table is not None:
        if not isinstance(config_table, dict):
            raise NvcheckerError("nvchecker __config__ must be a table")
        sanitized["__config__"] = {
            key: value for key, value in config_table.items() if key not in _REMOVED_CONFIG_KEYS
        }

    for key, value in config.items():
        if key == "__config__":
            continue
        if not isinstance(value, dict):
            raise NvcheckerError(f"nvchecker entry {key!r} must be a table")
        if value.get("source") == "cmd":
            raise NvcheckerError(
                f"Refusing to run nvchecker 'cmd' source in entry {key!r} from an AUR repository"
            )
        sanitized[key] = value

    if entry_name not in sanitized:
        raise NvcheckerError(f"nvchecker entry {entry_name!r} is missing")
    return sanitized


def _is_rate_limit_error(detail: str) -> bool:
    """Return whether nvchecker failure detail indicates an upstream rate limit."""
    return bool(_RATE_LIMIT_PATTERN.search(detail))


def _parse_events(stdout: str) -> list[dict[str, Any]]:
    """Extract JSON log event objects from nvchecker output."""
    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _github_token() -> str | None:
    """Read the optional GitHub API token for nvchecker from the environment."""
    token = os.environ.get(GITHUB_TOKEN_ENV, "").strip()
    return token or None


def _write_private_toml(directory: Path, prefix: str, content: str) -> Path:
    """Create a mode-0600 temporary TOML file and return its path."""
    temp_path: Path | None = None
    try:
        descriptor, temp_name = tempfile.mkstemp(
            prefix=prefix,
            suffix=".toml",
            dir=directory,
        )
        temp_path = Path(temp_name)
        try:
            handle = os.fdopen(descriptor, "w", encoding="utf-8")
        except OSError:
            os.close(descriptor)
            raise
        with handle:
            handle.write(content)
    except OSError as exc:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise NvcheckerError(f"Failed to write temporary nvchecker file: {exc}") from exc
    assert temp_path is not None
    return temp_path


def _write_keyfile(directory: Path, token: str) -> Path:
    """Write a private nvchecker keyfile that authenticates github.com requests."""
    content = _dump_toml({"keys": {"github.com": token}})
    return _write_private_toml(directory, ".flagman-nvchecker-key-", content)


def _invoke_nvchecker(
    config_path: Path,
    entry_name: str,
    keyfile_path: Path | None = None,
) -> str:
    """Run nvchecker and return the version for the selected entry."""
    command = [
        sys.executable,
        "-m",
        "nvchecker",
        "--logger=json",
        "--failures",
        "-c",
        str(config_path),
    ]
    env: dict[str, str] | None = None
    if keyfile_path is not None:
        command.extend(["-k", str(keyfile_path)])
        env = os.environ.copy()
        env.pop(GITHUB_TOKEN_ENV, None)
    try:
        result = subprocess.run(
            command,
            cwd=config_path.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=NVCHECKER_TIMEOUT_SECONDS,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise NvcheckerError("nvchecker timed out") from exc
    except OSError as exc:
        raise NvcheckerError(f"Failed to start nvchecker: {exc}") from exc

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        error_type = NvcheckerRateLimitError if _is_rate_limit_error(detail) else NvcheckerError
        if len(detail) > 500:
            detail = f"{detail[:500]}..."
        raise error_type(f"nvchecker exited with code {result.returncode}: {detail}")

    events = _parse_events(result.stdout or "")
    for event in events:
        if event.get("name") != entry_name:
            continue
        if event.get("event") == "no-result" or event.get("level") == "error":
            detail = str(event.get("error") or event.get("event") or "unknown error")
            if _is_rate_limit_error(detail):
                raise NvcheckerRateLimitError(
                    f"nvchecker reported a rate limit for {entry_name!r}: {detail}"
                )
            raise NvcheckerError(f"nvchecker reported an error for {entry_name!r}: {detail}")

    versions = [
        event["version"].strip()
        for event in events
        if event.get("name") == entry_name
        and event.get("event") in {"updated", "up-to-date"}
        and isinstance(event.get("version"), str)
        and event["version"].strip()
    ]
    if not versions:
        raise NvcheckerError(f"nvchecker returned no version for entry {entry_name!r}")
    return versions[-1]


def run_nvchecker(config_path: Path, package_name: str, package_base: str) -> str:
    """Run nvchecker against a package repository config and return its version."""
    config = load_nvchecker_config(config_path)
    entry_name = select_entry_name(config, package_name, package_base)
    sanitized = _sanitize_config(config, entry_name)
    sanitized_text = _dump_toml(sanitized)
    token = _github_token()

    temp_path: Path | None = None
    keyfile_path: Path | None = None
    try:
        temp_path = _write_private_toml(
            config_path.parent,
            ".flagman-nvchecker-",
            sanitized_text,
        )
        if token is not None:
            keyfile_path = _write_keyfile(config_path.parent, token)
        return _invoke_nvchecker(temp_path, entry_name, keyfile_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if keyfile_path is not None:
            keyfile_path.unlink(missing_ok=True)
