# Repository audit helpers (Milestone 12): secrets scan, dependency
# inventory, unsafe-pattern grep. Read-only; findings redact secret
# values. Allowlist: pass entries or a `.spanstack-audit-allowlist` file
# with one `path` / `path:line` / substring per line (# comments).
# An allowlisted finding is reported with reviewed=True, not hidden,
# unless the caller filters it out.
from __future__ import annotations

import contextlib
import json
import re
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

__all__ = [
    "audit_repo",
    "dependency_inventory",
    "load_allowlist",
    "scan_secrets",
    "scan_unsafe_patterns",
]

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
}
_TEXT_SUFFIXES = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".cfg",
    ".ini",
    ".sh",
    ".rs",
    ".html",
    ".css",
    ".env",
    "",
}
_MAX_BYTES = 2_000_000

# Patterns are assembled so this file does not itself contain literal
# example secrets that would trip the scan.
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("openai-style-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{32,}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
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
_UNSAFE_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("eval", re.compile(r"(?<![.\w])eval\s*\("), "code execution; use a safe parser"),
    ("exec", re.compile(r"(?<![.\w])exec\s*\("), "code execution; justify + sandbox"),
    ("shell-true", re.compile(r"shell\s*=\s*True"), "shell injection risk"),
    ("os-system", re.compile(r"\bos\.system\s*\("), "shell injection risk"),
    ("pickle-load", re.compile(r"\bpickle\.loads?\s*\("), "untrusted pickle = code execution"),
    ("yaml-unsafe-load", re.compile(r"\byaml\.load\s*\((?![^)]*SafeLoader)"), "use yaml.safe_load"),
    ("marshal-load", re.compile(r"\bmarshal\.loads?\s*\("), "untrusted marshal = code execution"),
]


def load_allowlist(root: str | Path, extra: Iterable[str] | None = None) -> list[str]:
    entries: list[str] = []
    path = Path(root) / ".spanstack-audit-allowlist"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                entries.append(line)
    if extra:
        entries.extend(extra)
    return entries


def _reviewed(rel: str, line_no: int, allowlist: list[str]) -> bool:
    return any(entry == rel or entry == f"{rel}:{line_no}" or entry in rel for entry in allowlist)


def _iter_text_files(root: Path) -> list[Path]:
    files = []
    for path in sorted(root.rglob("*")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if (
            path.is_file()
            and path.suffix in _TEXT_SUFFIXES
            and path.stat().st_size <= _MAX_BYTES
            and path.name not in {"uv.lock", "Cargo.lock"}
        ):
            files.append(path)
    return files


def scan_secrets(
    root: str | Path,
    *,
    allowlist: Iterable[str] | None = None,
    include_reviewed: bool = False,
) -> list[dict[str, Any]]:
    """Regex secrets scan. Values are redacted in findings."""
    root = Path(root)
    allowed = load_allowlist(root, allowlist)
    findings: list[dict[str, Any]] = []
    for path in _iter_text_files(root):
        rel = str(path.relative_to(root))
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, 1):
            for kind, pattern in _SECRET_PATTERNS:
                for m in pattern.finditer(line):
                    value = m.group(1) if m.lastindex else m.group(0)
                    if kind == "generic-assignment" and _PLACEHOLDER_RE.match(value.strip()):
                        continue
                    reviewed = _reviewed(rel, i, allowed)
                    if reviewed and not include_reviewed:
                        continue
                    findings.append(
                        {
                            "file": rel,
                            "line": i,
                            "kind": kind,
                            "reviewed": reviewed,
                            "excerpt": line.strip()[:80].replace(value, "***"),
                        }
                    )
    return findings


def scan_unsafe_patterns(
    root: str | Path,
    *,
    allowlist: Iterable[str] | None = None,
    include_reviewed: bool = True,
) -> list[dict[str, Any]]:
    """Grep for eval/exec/shell=True/pickle/... with reviewed flag.

    The scanner's own pattern definitions are excluded (this file)."""
    root = Path(root)
    allowed = load_allowlist(root, allowlist)
    self_rel = None
    with contextlib.suppress(ValueError):
        self_rel = str(Path(__file__).resolve().relative_to(root.resolve()))
    findings: list[dict[str, Any]] = []
    for path in _iter_text_files(root):
        if path.suffix not in {".py", ".js", ".ts", ".tsx"}:
            continue
        rel = str(path.relative_to(root))
        if rel == self_rel:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(lines, 1):
            if line.strip().startswith(("#", "//")):
                continue
            if re.match(r"\s*(async\s+)?def\s+(eval|exec)\s*\(", line):
                continue  # a method definition, not a builtin call
            for kind, pattern, advice in _UNSAFE_PATTERNS:
                if pattern.search(line):
                    reviewed = _reviewed(rel, i, allowed)
                    if reviewed and not include_reviewed:
                        continue
                    findings.append(
                        {
                            "file": rel,
                            "line": i,
                            "kind": kind,
                            "reviewed": reviewed,
                            "advice": advice,
                            "excerpt": line.strip()[:120],
                        }
                    )
    return findings


def _license_of(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("text") or value.get("file") or "NOASSERTION")
    if isinstance(value, str) and value:
        return value
    return "NOASSERTION"


def dependency_inventory(root: str | Path) -> list[dict[str, Any]]:
    """Inventory from pyproject.toml files, uv.lock, Cargo.toml and
    package.json: {name, version, license, ecosystem, source, purl}.
    Workspace packages are included (license as declared); transitive
    uv.lock entries have NOASSERTION license (lockfile carries none)."""
    root = Path(root)
    deps: dict[tuple[str, str], dict[str, Any]] = {}

    def add(name: str, version: str, license_: str, ecosystem: str, source: str) -> None:
        key = (ecosystem, name.lower())
        existing = deps.get(key)
        if existing and existing["license"] != "NOASSERTION":
            return
        purl_type = {"pypi": "pypi", "npm": "npm", "cargo": "cargo"}[ecosystem]
        deps[key] = {
            "name": name,
            "version": version,
            "license": license_,
            "ecosystem": ecosystem,
            "source": source,
            "purl": f"pkg:{purl_type}/{name}@{version}" if version else f"pkg:{purl_type}/{name}",
        }

    pyprojects = [root / "pyproject.toml"]
    if (root / "packages").is_dir():
        pyprojects += sorted((root / "packages").glob("*/pyproject.toml"))
    for path in pyprojects:
        if not path.is_file():
            continue
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            continue
        project = data.get("project", {})
        if project.get("name"):
            add(
                project["name"],
                str(project.get("version", "")),
                _license_of(project.get("license")),
                "pypi",
                str(path.relative_to(root)),
            )
        for spec in project.get("dependencies", []):
            name = re.split(r"[<>=!~\[\s;]", str(spec))[0]
            if name:
                add(name, "", "NOASSERTION", "pypi", str(path.relative_to(root)) + " (declared)")
    lock = root / "uv.lock"
    if lock.is_file():
        try:
            data = tomllib.loads(lock.read_text(encoding="utf-8"))
            for pkg in data.get("package", []):
                if pkg.get("name"):
                    add(pkg["name"], str(pkg.get("version", "")), "NOASSERTION", "pypi", "uv.lock")
        except tomllib.TOMLDecodeError:
            pass
    for path in sorted(root.rglob("package.json")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if data.get("name"):
            add(
                data["name"],
                str(data.get("version", "")),
                _license_of(data.get("license")),
                "npm",
                str(path.relative_to(root)),
            )
        for section in ("dependencies", "devDependencies"):
            for name, version in (data.get(section) or {}).items():
                add(
                    name,
                    str(version),
                    "NOASSERTION",
                    "npm",
                    str(path.relative_to(root)) + f" ({section})",
                )
    for path in sorted(root.rglob("Cargo.toml")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            continue
        pkg = data.get("package", {})
        workspace_pkg = data.get("workspace", {}).get("package", {})
        if pkg.get("name"):
            version = pkg.get("version")
            if isinstance(version, dict):  # version.workspace = true
                version = workspace_pkg.get("version", "")
            add(
                pkg["name"],
                str(version or ""),
                _license_of(pkg.get("license") or workspace_pkg.get("license")),
                "cargo",
                str(path.relative_to(root)),
            )
        for name, spec in (data.get("dependencies") or {}).items():
            version = (
                spec
                if isinstance(spec, str)
                else str(spec.get("version", ""))
                if isinstance(spec, dict)
                else ""
            )
            add(name, version, "NOASSERTION", "cargo", str(path.relative_to(root)) + " (declared)")
    return sorted(deps.values(), key=lambda d: (d["ecosystem"], d["name"].lower()))


def audit_repo(root: str | Path, *, allowlist: Iterable[str] | None = None) -> dict[str, Any]:
    """Combined audit report (read-only)."""
    secrets = scan_secrets(root, allowlist=allowlist, include_reviewed=True)
    unsafe = scan_unsafe_patterns(root, allowlist=allowlist)
    deps = dependency_inventory(root)
    return {
        "secrets": secrets,
        "secrets_unreviewed": [s for s in secrets if not s["reviewed"]],
        "unsafe_patterns": unsafe,
        "unsafe_unreviewed": [u for u in unsafe if not u["reviewed"]],
        "dependencies": deps,
        "summary": {
            "secret_findings": len(secrets),
            "secret_unreviewed": sum(1 for s in secrets if not s["reviewed"]),
            "unsafe_findings": len(unsafe),
            "unsafe_unreviewed": sum(1 for u in unsafe if not u["reviewed"]),
            "dependencies": len(deps),
        },
    }
