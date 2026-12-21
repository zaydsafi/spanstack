# Release tooling (Milestone 12): version bump, changelog/notes,
# artifacts + SBOM + checksums + local signing, pre-release validation.
#
# Nothing here publishes anything. Artifact builds run `uv build`
# (hatchling backend) into a caller-chosen directory; signing is local
# HMAC-SHA256 or RSA-SHA256 (PKCS#1 v1.5, pure-Python math over caller
# supplied key components) -- it is not a substitute for a real release
# signing setup (sigstore / GPG / platform code-signing are PLANNED).
from __future__ import annotations

import difflib
import hashlib
import hmac
import json
import os
import re
import secrets as _secrets
import subprocess
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

__all__ = [
    "build_artifacts",
    "bump_version",
    "changelog_from_commits",
    "find_version_locations",
    "generate_changelog",
    "generate_rsa_keypair",
    "generate_sbom",
    "normalize_version",
    "parse_conventional_commits",
    "release_notes",
    "sign_file",
    "validate_release",
    "verify_sha256sums",
    "verify_signature",
    "version_support_matrix",
    "write_sha256sums",
]

_SKIP_DIRS = {".git", ".venv", "target", "node_modules", "__pycache__", "dist"}
_VERSION_INPUT_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-alpha|a0|-beta|b0|-rc\.(\d+)|rc(\d+))?$")


def normalize_version(version: str) -> dict[str, str]:
    """{'display': 0.14.0-alpha, 'pep440': 0.14.0a0, 'plain': 0.14.0}."""
    m = _VERSION_INPUT_RE.fullmatch(version.strip())
    if not m:
        raise ValueError(
            f"unsupported version {version!r} (want X.Y.Z, X.Y.Z-alpha, X.Y.Za0, X.Y.Z-rc.N)"
        )
    base = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
    raw = version.strip()
    if "alpha" in raw or raw.endswith("a0"):
        return {"display": f"{base}-alpha", "pep440": f"{base}a0", "plain": base}
    if "beta" in raw or raw.endswith("b0"):
        return {"display": f"{base}-beta", "pep440": f"{base}b0", "plain": base}
    rc = m.group(4) or m.group(5)
    if rc:
        return {"display": f"{base}-rc.{rc}", "pep440": f"{base}rc{rc}", "plain": base}
    return {"display": base, "pep440": base, "plain": base}


def _style_of(current: str) -> str:
    if re.fullmatch(r"\d+\.\d+\.\d+[ab]\d+", current) or re.fullmatch(
        r"\d+\.\d+\.\d+rc\d+", current
    ):
        return "pep440"
    if "-" in current:
        return "display"
    return "plain"


def find_version_locations(root: str | Path) -> list[dict[str, Any]]:
    """All version strings a bump must move together: root + package
    pyproject.toml, ``__version__`` assignments, JS package.json
    (version + @spanstack/* deps), Cargo workspace/desktop, tauri.conf.json.
    Lockfiles (uv.lock/Cargo.lock), CHANGELOG/README and tests are
    excluded -- lockfiles regenerate, docs are edited by the releaser,
    tests should assert behaviour not a hard-coded version (existing
    hard-coded asserts are reported by validate_release)."""
    root = Path(root)
    locations: list[dict[str, Any]] = []

    def add(path: Path, kind: str, current: str, pattern: str) -> None:
        locations.append(
            {
                "path": str(path.relative_to(root)),
                "kind": kind,
                "current": current,
                "style": _style_of(current),
                "pattern": pattern,
            }
        )

    def scan(path: Path, kind: str, pattern: str) -> None:
        if not path.is_file():
            return
        for m in re.finditer(pattern, path.read_text(encoding="utf-8")):
            add(path, kind, m.group(1), pattern)

    scan(root / "pyproject.toml", "pyproject", r'(?m)^version\s*=\s*"([^"]+)"')
    scan(
        root / "Cargo.toml",
        "cargo-workspace",
        r'(?ms)\[workspace\.package\].*?^version\s*=\s*"([^"]+)"',
    )
    for pkg in sorted((root / "packages").glob("*")) if (root / "packages").is_dir() else []:
        scan(pkg / "pyproject.toml", "pyproject", r'(?m)^version\s*=\s*"([^"]+)"')
        src = pkg / "src"
        if src.is_dir():
            for py in sorted(src.rglob("*.py")):
                if "__pycache__" in py.parts:
                    continue
                scan(py, "python-version", r'(?m)^__version__\s*=\s*"([^"]+)"')
    for base in (root / "packages", root / "apps", root / "native"):
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if any(part in _SKIP_DIRS for part in path.parts) or not path.is_file():
                continue
            if path.name == "package.json":
                scan(path, "js-version", r'"version"\s*:\s*"([^"]+)"')
                scan(path, "js-spanstack-dep", r'"@spanstack/[^"]+"\s*:\s*"([^"]+)"')
            elif path.name == "Cargo.toml" and "native" not in path.parts:
                scan(path, "cargo", r'(?m)^version\s*=\s*"([^"]+)"')
            elif path.name == "tauri.conf.json":
                scan(path, "tauri", r'"version"\s*:\s*"([^"]+)"')
            elif path.name == "pyproject.toml" and "native" in path.parts:
                scan(path, "pyproject", r'(?m)^version\s*=\s*"([^"]+)"')
    # De-duplicate identical (path, kind, current) from overlapping scans.
    seen: set[tuple[str, str, str]] = set()
    unique = []
    for loc in locations:
        key = (loc["path"], loc["kind"], loc["current"])
        if key not in seen:
            seen.add(key)
            unique.append(loc)
    return unique


def bump_version(
    root: str | Path,
    new_version: str,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Atomically bump every version location (dry-run diff by default).

    All files are rewritten in memory first; on apply each file is
    written via a temp file + os.replace, and originals are restored
    if any write fails (all-or-nothing across the tree)."""
    root = Path(root)
    forms = normalize_version(new_version)
    locations = find_version_locations(root)
    if not locations:
        raise ValueError(f"no version locations found under {root}")
    by_path: dict[str, list[dict[str, Any]]] = {}
    for loc in locations:
        by_path.setdefault(loc["path"], []).append(loc)
    planned: dict[Path, tuple[str, str]] = {}
    changes: list[dict[str, str]] = []
    for rel, locs in sorted(by_path.items()):
        path = root / rel
        original = path.read_text(encoding="utf-8")
        updated = original
        for loc in locs:
            target = forms[loc["style"]]
            if loc["current"] == target:
                continue
            updated = updated.replace(f'"{loc["current"]}"', f'"{target}"')
            changes.append({"path": rel, "kind": loc["kind"], "from": loc["current"], "to": target})
        if updated != original:
            planned[path] = (original, updated)
    diff = "".join(
        "".join(
            difflib.unified_diff(
                orig.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=str(p.relative_to(root)),
                tofile=str(p.relative_to(root)),
            )
        )
        for p, (orig, new) in sorted(planned.items())
    )
    if not dry_run and planned:
        done: list[Path] = []
        try:
            for path, (_orig, new) in planned.items():
                tmp = path.with_suffix(path.suffix + ".spanstack-tmp")
                tmp.write_text(new, encoding="utf-8")
                os.replace(tmp, path)
                done.append(path)
        except OSError:
            for path in done:  # roll back
                path.write_text(planned[path][0], encoding="utf-8")
            raise
    return {
        "new_version": forms["display"],
        "dry_run": dry_run,
        "locations": len(locations),
        "files_changed": len(planned),
        "changes": changes,
        "diff": diff,
    }


# --------------------------------------------------------------------------
# Conventional commits -> changelog / release notes
# --------------------------------------------------------------------------

_COMMIT_RE = re.compile(
    r"^(feat|fix|perf|refactor|docs|test|build|ci|chore|style|revert)"
    r"(?:\(([^)]+)\))?(!)?:\s*(.+)$"
)
_SECTIONS = [
    ("feat", "Features"),
    ("fix", "Bug fixes"),
    ("perf", "Performance"),
    ("refactor", "Refactoring"),
    ("docs", "Documentation"),
    ("test", "Tests"),
    ("build", "Build"),
    ("ci", "CI"),
    ("chore", "Chores"),
    ("style", "Style"),
    ("revert", "Reverts"),
]


def parse_conventional_commits(lines: Sequence[str]) -> list[dict[str, Any]]:
    """Parse 'type(scope)!: subject' lines; non-conforming lines are
    kept as type 'other' (never silently dropped)."""
    commits = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = _COMMIT_RE.match(line)
        if m:
            commits.append(
                {
                    "type": m.group(1),
                    "scope": m.group(2) or "",
                    "breaking": bool(m.group(3)),
                    "subject": m.group(4).strip(),
                    "raw": line,
                }
            )
        else:
            commits.append(
                {
                    "type": "other",
                    "scope": "",
                    "breaking": "BREAKING" in line.upper(),
                    "subject": line,
                    "raw": line,
                }
            )
    return commits


def generate_changelog(commits: Sequence[dict[str, Any]], version: str, *, date: str = "") -> str:
    forms = normalize_version(version)
    lines = [f"## {forms['display']}" + (f" — {date}" if date else ""), ""]
    breaking = [c for c in commits if c.get("breaking")]
    if breaking:
        lines += ["### Breaking changes", ""]
        lines += [f"- {c['subject']}" for c in breaking] + [""]
    for kind, title in _SECTIONS + [("other", "Other")]:
        group = [c for c in commits if c["type"] == kind]
        if group:
            lines += [f"### {title}", ""]
            for c in group:
                scope = f"**{c['scope']}**: " if c.get("scope") else ""
                lines.append(f"- {scope}{c['subject']}")
            lines.append("")
    if not commits:
        lines += ["- No commits in range.", ""]
    return "\n".join(lines)


def changelog_from_commits(
    root: str | Path,
    version: str,
    *,
    since: str | None = None,
    date: str = "",
) -> str:
    """Changelog section from `git log` subjects (since a ref, or all)."""
    cmd = ["git", "-C", str(root), "log", "--pretty=%s"]
    if since:
        cmd.append(f"{since}..HEAD")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"git log failed: {proc.stderr.strip()[:300]}")
    return generate_changelog(
        parse_conventional_commits(proc.stdout.splitlines()), version, date=date
    )


def release_notes(
    version: str,
    *,
    changelog_section: str = "",
    highlights: Sequence[str] = (),
) -> str:
    forms = normalize_version(version)
    lines = [
        f"# Spanstack {forms['display']}",
        "",
        "Alpha release. No stability promise; trademark/domain/"
        "namespace clearance (section 0.8) is required before any "
        "public launch and is NOT done.",
        "",
    ]
    if highlights:
        lines += ["## Highlights", ""] + [f"- {h}" for h in highlights] + [""]
    if changelog_section:
        lines += ["## Changes", "", changelog_section]
    lines += [
        "## Verify your download",
        "",
        "Check SHA256SUMS, then the SBOM (sbom.spdx.json) and "
        "signature files shipped with the artifacts.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Artifacts, checksums, SBOM, signing
# --------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_artifacts(
    root: str | Path,
    out_dir: str | Path,
    *,
    packages: Sequence[str] | None = None,
    include_js: bool = True,
    uv: str = "uv",
) -> dict[str, Any]:
    """Build sdist+wheel per Python package via `uv build`, JS tarballs
    via tarfile. Returns artifact list with sha256. Publishes nothing."""
    root, out = Path(root), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pkg_root = root / "packages"
    names = (
        list(packages)
        if packages
        else sorted(p.name for p in pkg_root.iterdir() if (p / "pyproject.toml").is_file())
    )
    built: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for name in names:
        pkg = pkg_root / name
        proc = subprocess.run(
            [uv, "build", str(pkg), "--out-dir", str(out), "--no-create-gitignore"],
            capture_output=True,
            text=True,
            timeout=600,
            cwd=root,
        )
        if proc.returncode != 0:
            failures.append({"package": name, "error": (proc.stderr or proc.stdout)[-500:]})
    if include_js:
        js_root = root / "packages" / "spanstack-frontend" / "js"
        if js_root.is_dir():
            for pkg_json in sorted(js_root.glob("*/package.json")):
                data = json.loads(pkg_json.read_text(encoding="utf-8"))
                tar_name = data["name"].lstrip("@").replace("/", "-") + f"-{data['version']}.tgz"
                dest = out / tar_name
                with tarfile.open(dest, "w:gz") as tar:
                    for f in sorted(pkg_json.parent.rglob("*")):
                        if f.is_file() and "node_modules" not in f.parts:
                            tar.add(f, arcname=f"package/{f.relative_to(pkg_json.parent)}")
    for f in sorted(out.iterdir()):
        if f.is_file() and f.suffix in {".whl", ".gz", ".tgz", ".zip"}:
            built.append({"file": f.name, "size": f.stat().st_size, "sha256": _sha256_file(f)})
    return {"out_dir": str(out), "artifacts": built, "failures": failures}


def write_sha256sums(directory: str | Path, filename: str = "SHA256SUMS") -> dict[str, Any]:
    directory = Path(directory)
    lines = []
    for f in sorted(directory.iterdir()):
        if f.is_file() and f.name != filename and not f.name.endswith(".sig"):
            lines.append(f"{_sha256_file(f)}  {f.name}")
    (directory / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"file": str(directory / filename), "entries": len(lines)}


def verify_sha256sums(directory: str | Path, filename: str = "SHA256SUMS") -> dict[str, Any]:
    directory = Path(directory)
    sums = directory / filename
    if not sums.is_file():
        return {"ok": False, "checked": 0, "problems": [f"{filename} missing"]}
    problems, checked = [], 0
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition("  ")
        target = directory / name.strip()
        checked += 1
        if not target.is_file():
            problems.append(f"{name}: missing")
        elif _sha256_file(target) != digest.strip():
            problems.append(f"{name}: checksum mismatch")
    return {"ok": not problems, "checked": checked, "problems": problems}


def generate_sbom(root: str | Path) -> dict[str, Any]:
    """SPDX 2.3 JSON SBOM from pyproject/package.json/Cargo manifests.
    Licenses are as declared in manifests (MIT for Spanstack packages);
    unknown licenses are NOASSERTION, never guessed."""
    from spanstack_cli.audit import dependency_inventory

    root = Path(root)
    packages = []
    for dep in dependency_inventory(root):
        packages.append(
            {
                "SPDXID": "SPDXRef-Package-"
                + re.sub(r"[^A-Za-z0-9.-]+", "-", f"{dep['ecosystem']}-{dep['name']}"),
                "name": dep["name"],
                "versionInfo": dep.get("version") or "NOASSERTION",
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": dep.get("license") or "NOASSERTION",
                "supplier": "NOASSERTION",
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": dep.get("purl", "NOASSERTION"),
                    }
                ],
            }
        )
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "spanstack-sbom",
        "documentNamespace": "https://spanstack.invalid/spdx/spanstack-sbom",
        "creationInfo": {
            "created": "1970-01-01T00:00:00Z",
            "creators": ["Tool: spanstack_cli.release"],
        },
        "packages": packages,
        "hasExtractedLicensingInfos": [],
    }


# --- signing ---------------------------------------------------------------


def _is_probable_prime(n: int, rounds: int = 24) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = 2 + _secrets.randbelow(n - 3)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits: int) -> int:
    while True:
        cand = _secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(cand):
            return cand


def generate_rsa_keypair(bits: int = 2048) -> dict[str, int]:
    """Pure-Python RSA keypair {n, e, d}. For local release signing
    demos/tests; production should use audited tooling + HSM/KMS.
    Small bit sizes are for tests only and are NOT secure."""
    if bits < 512:
        raise ValueError("bits must be >= 512 (2048+ for anything real)")
    e = 65537
    while True:
        p, q = _gen_prime(bits // 2), _gen_prime(bits - bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        if phi % e == 0:
            continue
        return {"n": p * q, "e": e, "d": pow(e, -1, phi)}


_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")


def _rsa_sign(digest: bytes, n: int, d: int) -> bytes:
    k = (n.bit_length() + 7) // 8
    t = _DIGEST_INFO_SHA256 + digest
    if k < len(t) + 11:
        raise ValueError("RSA key too small for SHA-256 PKCS#1 v1.5")
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")


def _rsa_verify(digest: bytes, sig: bytes, n: int, e: int) -> bool:
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
    t = _DIGEST_INFO_SHA256 + digest
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


def sign_file(
    path: str | Path, key: bytes | dict[str, int], *, algorithm: str = "hmac-sha256"
) -> dict[str, Any]:
    """Sign a file; writes ``<file>.sig`` JSON. HMAC key is bytes (keep
    it in a secret store, never in the repo); RSA key is {n, d}."""
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).digest()
    if algorithm == "hmac-sha256":
        if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
            raise ValueError("HMAC key must be >=16 bytes")
        sig = hmac.new(bytes(key), digest, hashlib.sha256).hexdigest()
    elif algorithm == "rsa-sha256":
        if not isinstance(key, dict) or "n" not in key or "d" not in key:
            raise ValueError("RSA signing key must be {'n': int, 'd': int}")
        sig = _rsa_sign(digest, key["n"], key["d"]).hex()
    else:
        raise ValueError(f"unknown algorithm {algorithm!r}")
    record = {"file": path.name, "algorithm": algorithm, "sha256": digest.hex(), "signature": sig}
    sig_path = path.with_name(path.name + ".sig")
    sig_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return {**record, "sig_file": str(sig_path)}


def verify_signature(path: str | Path, key: bytes | dict[str, int]) -> bool:
    """Verify ``<file>.sig`` (HMAC bytes key, or RSA {'n','e'})."""
    path = Path(path)
    sig_path = path.with_name(path.name + ".sig")
    if not sig_path.is_file():
        return False
    record = json.loads(sig_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(path.read_bytes()).digest()
    if record.get("sha256") != digest.hex():
        return False
    if record["algorithm"] == "hmac-sha256":
        if not isinstance(key, (bytes, bytearray)):
            return False
        expected = hmac.new(bytes(key), digest, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, record["signature"])
    if record["algorithm"] == "rsa-sha256":
        if not isinstance(key, dict) or "n" not in key or "e" not in key:
            return False
        return _rsa_verify(digest, bytes.fromhex(record["signature"]), key["n"], key["e"])
    return False


# --------------------------------------------------------------------------
# Validation / support matrix
# --------------------------------------------------------------------------


def validate_release(root: str | Path) -> dict[str, Any]:
    """Pre-release checks list. Each: {name, ok, detail}. A failing
    section-0.8 gate is expected pre-launch and reported, not hidden."""
    root = Path(root)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    locations = find_version_locations(root)
    currents = sorted({loc["current"] for loc in locations})
    # Desktop/tauri use the plain form (0.11.0) of the same release.
    displays = sorted({normalize_version(c)["plain"] for c in currents})
    add(
        "version-consistency",
        len(displays) == 1,
        f"{len(locations)} locations, versions: {currents}",
    )
    add("changelog-present", (root / "CHANGELOG.md").is_file(), "CHANGELOG.md at repo root")
    if (root / "CHANGELOG.md").is_file() and displays:
        text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        add("changelog-entry", displays[0] in text, f"entry for {displays[0]}")
    add("license-present", (root / "LICENSE").is_file(), "LICENSE at repo root")
    hardcoded = []
    needles = [f"{displays[0]}-alpha", f"{displays[0]}a0"] if displays else []
    for test in (
        (root / "packages").rglob("tests/test_*.py") if (root / "packages").is_dir() else []
    ):
        text = test.read_text(encoding="utf-8")
        if any(n in text for n in needles):
            hardcoded.append(str(test.relative_to(root)))
    add(
        "no-hardcoded-version-in-tests",
        not hardcoded,
        f"tests hard-coding {displays}: {hardcoded}"
        if hardcoded
        else "no test hard-codes the version",
    )
    try:
        from spanstack_cli.audit import scan_secrets

        findings = scan_secrets(root)
        add("secrets-scan", not findings, f"{len(findings)} unallowlisted finding(s)")
    except Exception as exc:  # audit module is ours; surface, don't hide
        add("secrets-scan", False, f"scan error: {exc}")
    add(
        "section-0.8-gates",
        False,
        "trademark/domain/namespace/CI/hosting NOT cleared -- REQUIRED "
        "before public launch (expected failure pre-launch)",
    )
    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "version": displays[0] if displays else None,
    }


def version_support_matrix() -> list[dict[str, str]]:
    return [
        {
            "line": "0.14.0-alpha (current)",
            "status": "supported (alpha)",
            "notes": "latest alpha; fixes land here until next minor",
        },
        {
            "line": "older alphas (<=0.10.0-alpha)",
            "status": "unsupported",
            "notes": "upgrade to latest alpha; see upgrade check",
        },
        {"line": "1.0.0", "status": "PLANNED", "notes": "gated on section 0.8 checks + API freeze"},
        {"line": "LTS", "status": "PLANNED", "notes": "no LTS line exists; decision after 1.0.0"},
    ]
