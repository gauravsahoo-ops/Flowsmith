"""Semantic version helpers for connector releases (MAJOR.MINOR.PATCH)."""

from __future__ import annotations

import re

_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


class InvalidConnectorVersion(ValueError):
    """Raised when a connector version is not valid MAJOR.MINOR.PATCH."""


def is_valid_semver(value: str | None) -> bool:
    return bool(value and _VERSION_RE.match(str(value).strip()))


def require_version(value: str, what: str = "Connector version") -> str:
    text = str(value or "").strip()
    if not _VERSION_RE.match(text):
        raise InvalidConnectorVersion(
            f"{what} '{value}' is invalid; expected semantic version MAJOR.MINOR.PATCH (e.g. 1.0.0)."
        )
    return text


def parse_version(value: str) -> tuple[int, int, int]:
    text = require_version(value)
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


# Historical name used by callers.
version_tuple = parse_version


def compare_versions(left: str, right: str) -> int:
    a, b = parse_version(left), parse_version(right)
    return (a > b) - (a < b)


def latest_version(versions: list[str] | tuple[str, ...]) -> str | None:
    valid = [str(v) for v in versions if is_valid_semver(v)]
    if not valid:
        return None
    return max(valid, key=parse_version)


def bump_version(value: str, part: str) -> str:
    major, minor, patch = parse_version(value)
    kind = (part or "").strip().lower()
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    if kind in ("patch", "fix"):
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError("part must be one of: major, minor, patch")
