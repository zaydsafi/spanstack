# Minimal semver: parse/compare + range checks (stdlib only).
# Ranges: comma/space separated AND clauses with >=, <=, >, <, ==, !=,
# ^ (compatible), ~ (patch-level), bare version (exact), * / x wildcards.
from __future__ import annotations

import re
from functools import total_ordering

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


@total_ordering
class Version:
    """A semantic version such as ``1.2.3`` or ``0.11.0-alpha``."""

    __slots__ = ("major", "minor", "patch", "prerelease")

    def __init__(self, major: int, minor: int, patch: int, prerelease: str = "") -> None:
        self.major = major
        self.minor = minor
        self.patch = patch
        self.prerelease = prerelease

    @classmethod
    def parse(cls, text: str) -> Version:
        match = _VERSION_RE.match(str(text).strip())
        if not match:
            raise ValueError(f"invalid semantic version: {text!r}")
        return cls(
            int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4) or ""
        )

    def _key(self) -> tuple:
        # A release outranks any prerelease of the same core version;
        # prerelease identifiers compare numerically when numeric.
        if not self.prerelease:
            pre: tuple = (1,)
        else:
            parts = []
            for part in self.prerelease.split("."):
                parts.append((0, int(part), "") if part.isdigit() else (1, 0, part))
            pre = (0, tuple(parts))
        return (self.major, self.minor, self.patch, pre)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and self._key() == other._key()

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"
        return f"{core}-{self.prerelease}" if self.prerelease else core

    def __repr__(self) -> str:
        return f"Version({str(self)!r})"


def _clause_ok(version: Version, clause: str) -> bool:
    clause = clause.strip()
    if clause in ("", "*", "x", "X", "latest"):
        return True
    for op in (">=", "<=", "!=", "==", ">", "<", "^", "~", "="):
        if clause.startswith(op):
            target_text = clause[len(op) :].strip()
            break
    else:
        op, target_text = "==", clause
    if target_text.endswith((".x", ".X", ".*")):
        base = target_text[:-2].split(".")
        nums = [version.major, version.minor, version.patch]
        return all(nums[i] == int(base[i]) for i in range(min(len(base), 3)))
    # Allow partial versions in ranges ("1", "1.2") by padding with zeros.
    parts = target_text.split("-")[0].split(".")
    if len(parts) < 3 and all(p.isdigit() for p in parts):
        suffix = target_text[len(".".join(parts)) :]
        target_text = ".".join(parts + ["0"] * (3 - len(parts))) + suffix
    target = Version.parse(target_text)
    if op in ("==", "="):
        return version == target
    if op == "!=":
        return version != target
    if op == ">=":
        return version >= target
    if op == "<=":
        return version <= target
    if op == ">":
        return version > target
    if op == "<":
        return version < target
    if op == "^":  # compatible: same left-most non-zero component
        if version < target:
            return False
        if target.major > 0:
            return version.major == target.major
        if target.minor > 0:
            return version.major == 0 and version.minor == target.minor
        return version.major == 0 and version.minor == 0 and version.patch == target.patch
    if op == "~":  # patch-level changes only
        return version >= target and version.major == target.major and version.minor == target.minor
    raise ValueError(f"unsupported version clause: {clause!r}")


def satisfies(version: str | Version, range_text: str | None) -> bool:
    """True when ``version`` matches every clause of ``range_text``."""
    if not range_text:
        return True
    parsed = version if isinstance(version, Version) else Version.parse(version)
    clauses = [c for c in re.split(r"[,\s]+", str(range_text).strip()) if c]
    # Re-join an operator split from its version (">= 1.0.0").
    merged: list[str] = []
    for clause in clauses:
        if merged and merged[-1] in (">=", "<=", "!=", "==", ">", "<", "^", "~", "="):
            merged[-1] += clause
        else:
            merged.append(clause)
    return all(_clause_ok(parsed, clause) for clause in merged)


def validate_range(range_text: str) -> None:
    """Raise ValueError when a range string cannot be parsed."""
    satisfies("0.0.0", range_text)
