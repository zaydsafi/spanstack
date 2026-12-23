#!/usr/bin/env python3
"""Scan tracked files for committed secrets. Stdlib only, no network.

Usage:
    python3 scripts/secret-scan.py [--root DIR] [--allowlist FILE]
                                   [--include-reviewed] [--json] [PATH ...]

With no PATH arguments, scans the files tracked by git under --root
(`git ls-files`); if --root is not a git work tree, walks the tree
skipping .git/.venv/node_modules/target/__pycache__/dist. Explicit
PATH arguments (files or directories) override the tracked-file list.

Findings never print the secret value (redacted to ``***``).

Allowlist: `.spanstack-audit-allowlist` in --root (or --allowlist),
one entry per line, ``#`` comments allowed. An entry matches a finding
when it equals the repo-relative path, ``path:line``, or is a substring
of the path -- the same format spanstack_cli.audit uses. Allowlisted
findings are "reviewed": hidden unless --include-reviewed, and they do
not affect the exit code. Review every entry; an allowlist line is a
claim that a human checked that exact spot.

Exit codes: 0 = no unreviewed findings, 1 = unreviewed findings,
2 = usage or I/O error (bad path, unreadable allowlist, git failure).

This is a regex tripwire, not proof of cleanliness: it catches common
key/token shapes and credential assignments. It cannot see secrets in
binaries, encoded/obfuscated values, or history already pushed --
rotate anything it finds; deleting the line is not enough.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

_SKIP_DIRS = {
    ".git",
    ".venv",
    "target",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "dist",
    "docs-site",
}
_MAX_BYTES = 2_000_000

# Patterns are assembled so this file does not itself contain literal
# example secrets that would trip the scan.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-fine-grained-token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("openai-style-key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{32,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("pypi-token", re.compile(r"\bpypi-[A-Za-z0-9_\-]{50,}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    (
        "url-credentials",
        re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/:@'\"]+:([^\s/@'\"]{8,})@"),
    ),
    (
        "generic-assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret(?:_key)?|password|passwd|auth[_-]?token)"
            r"\s*[:=]\s*['\"]([^'\"]{12,})['\"]"
        ),
    ),
    ("bearer-token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]{24,}")),
]
_PLACEHOLDER_RE = re.compile(
    r"(?i)^(x+|\*+|changeme|change-me|example|placeholder|redacted|"
    r"test|dummy|fake|sample|your[-_].*|<.*>|\$\{.*\}|os\.environ.*|"
    r"secrets\..*|nxk_.*|nx_.*)$"
)
# Fixture values announce themselves ("test-secret-...", "fake-token-...",
# "sk_test_..."). A high-entropy real credential containing one of these
# marker words is implausible; a human-chosen one containing "password"
# or "secret" at low entropy/length is a fixture or already worthless.
# Anything else still flags and needs a reviewed allowlist entry.
_MARKER_RE = re.compile(
    r"(?i)(test|fake|dummy|example|sample|fixture|demo|changeme|"
    r"placeholder|not[-_ ]?a[-_ ]?real|dev[-_ ]?only)"
)
_LOW_ENTROPY_RE = re.compile(r"^[a-z0-9\-_ ]+$")


def _is_placeholder(value: str) -> bool:
    value = value.strip()
    if _PLACEHOLDER_RE.match(value) or _MARKER_RE.search(value):
        return True
    lowered = value.lower()
    return (
        ("password" in lowered or "secret" in lowered)
        and len(value) <= 32
        and bool(_LOW_ENTROPY_RE.match(lowered))
    )


def load_allowlist(path: Path | None) -> list[str]:
    if path is None or not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            entries.append(line)
    return entries


def _reviewed(rel: str, line_no: int, allowlist: list[str]) -> bool:
    return any(entry == rel or entry == f"{rel}:{line_no}" or entry in rel for entry in allowlist)


def _tracked_files(root: Path) -> list[Path] | None:
    """git-tracked files under root, or None if root is not a work tree."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    names = proc.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [root / name for name in names if name]


def _walk(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                if any(part in _SKIP_DIRS for part in child.parts):
                    continue
                if child.is_file():
                    files.append(child)
    return files


def _has_key_body(lines: list[str], line_no: int) -> bool:
    for following in lines[line_no : line_no + 5]:
        stripped = following.strip().strip("\"',)")
        if "END" in stripped and "PRIVATE KEY" in stripped:
            return True
        if re.fullmatch(r"[A-Za-z0-9+/=]{40,}", stripped):
            return True
    return any("PRIVATE KEY-----" in line and "END" in line for line in lines)


def scan(
    root: Path,
    files: list[Path],
    allowlist: list[str],
    *,
    include_reviewed: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Return (findings, files_scanned). Values are redacted."""
    findings: list[dict[str, Any]] = []
    scanned = 0
    for path in files:
        try:
            if path.stat().st_size > _MAX_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:8192]:
            continue  # binary
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        scanned += 1
        try:
            rel = str(path.relative_to(root))
        except ValueError:
            rel = str(path)
        lines = text.splitlines()
        for line_no, line in enumerate(lines, 1):
            for kind, pattern in _PATTERNS:
                for match in pattern.finditer(line):
                    value = match.group(1) if match.lastindex else match.group(0)
                    if kind in {"generic-assignment", "url-credentials", "bearer-token"} and (
                        _is_placeholder(value)
                    ):
                        continue
                    if kind == "private-key-block" and not _has_key_body(lines, line_no):
                        # A lone BEGIN header (e.g. asserting a generated
                        # PEM's prefix) is not key material; require an
                        # END marker or a base64 body line after it.
                        continue
                    reviewed = _reviewed(rel, line_no, allowlist)
                    if reviewed and not include_reviewed:
                        continue
                    findings.append(
                        {
                            "file": rel,
                            "line": line_no,
                            "kind": kind,
                            "reviewed": reviewed,
                            "excerpt": line.strip()[:80].replace(value, "***"),
                        }
                    )
    return findings, scanned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="secret-scan",
        description="Scan tracked files for committed secrets (values redacted).",
        epilog="Exit codes: 0 clean, 1 unreviewed findings, 2 usage/I/O error.",
    )
    parser.add_argument("--root", default=".", help="Repository root (default: .)")
    parser.add_argument(
        "--allowlist",
        help="Allowlist file (default: <root>/.spanstack-audit-allowlist)",
    )
    parser.add_argument(
        "--include-reviewed",
        action="store_true",
        help="Also report allowlisted (reviewed) findings",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON")
    parser.add_argument(
        "paths",
        nargs="*",
        help="Files/directories to scan instead of git-tracked files",
    )
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"error: --root {args.root!r} is not a directory", file=sys.stderr)
        return 2
    allowlist_path = Path(args.allowlist) if args.allowlist else root / ".spanstack-audit-allowlist"
    if args.allowlist and not allowlist_path.is_file():
        print(f"error: allowlist {args.allowlist!r} not found", file=sys.stderr)
        return 2
    try:
        allowlist = load_allowlist(allowlist_path)
    except OSError as exc:
        print(f"error: cannot read allowlist: {exc}", file=sys.stderr)
        return 2

    if args.paths:
        missing = [p for p in args.paths if not Path(p).exists()]
        if missing:
            print(f"error: path not found: {missing[0]}", file=sys.stderr)
            return 2
        files = _walk([Path(p) for p in args.paths])
    else:
        files = _tracked_files(root)
        if files is None:
            files = _walk([root])

    findings, scanned = scan(root, files, allowlist, include_reviewed=args.include_reviewed)
    unreviewed = [f for f in findings if not f["reviewed"]]
    if args.json:
        print(
            json.dumps(
                {"findings": findings, "unreviewed": len(unreviewed), "files_scanned": scanned},
                indent=2,
            )
        )
    else:
        for finding in findings:
            tag = "reviewed" if finding["reviewed"] else "SECRET?"
            print(
                f"{tag} {finding['file']}:{finding['line']} "
                f"[{finding['kind']}] {finding['excerpt']}"
            )
        print(
            f"secret-scan: {scanned} file(s) scanned, "
            f"{len(unreviewed)} unreviewed finding(s)"
            + (f", {len(findings) - len(unreviewed)} reviewed" if args.include_reviewed else "")
        )
        if unreviewed:
            print(
                "hint: rotate any real secret found (removing the line is not enough); "
                "for a checked false positive add 'path:line' with a reason comment to "
                ".spanstack-audit-allowlist",
                file=sys.stderr,
            )
    return 1 if unreviewed else 0


if __name__ == "__main__":
    raise SystemExit(main())
