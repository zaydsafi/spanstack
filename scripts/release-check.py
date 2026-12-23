#!/usr/bin/env python3
"""Release packaging check for Spanstack (build + inspect + clean install).

Default run (fast, the publishable chain):

1. Builds wheels + sdists with ``uv build`` for the root ``spanstack``
   meta-package, the core -> http -> routing -> mvc -> cli chain, and
   their transitive workspace dependencies (templates, validation, orm,
   database, frontend) -- i.e. everything a default ``spanstack``
   install needs.
2. Inspects every wheel/sdist: distribution metadata (name, version,
   readme, license, project URLs, authors, classifiers, keywords),
   package contents (including ``.spans`` views and CLI app templates),
   the ``spanstack`` console entry point, and that no ``__pycache__`` /
   ``.pyc`` / test files leak into the artifacts.
3. Writes ``SHA256SUMS`` and an SPDX 2.3 JSON SBOM (``sbom.spdx.json``)
   covering the built artifacts.
4. Creates a clean venv and installs ``spanstack`` from the built wheels
   only (``uv pip install --no-index --find-links <wheels>``), then
   smokes ``spanstack --version`` / ``--help`` / ``doctor`` /
   ``new`` (MVC app) and boots the generated app with the dev server,
   checking it answers HTTP 200.

``doctor`` note: it checks all 82 ecosystem packages, so on the small
default install it correctly reports the optional packages as MISSING
and exits 1. This script asserts that every package in the default
install *is* present and that the only missing ones are optional.
Use ``--full`` to additionally build all 82 packages, install
``spanstack[full]`` into a second clean venv, and require
``spanstack doctor`` to pass there.

Nothing is published or uploaded; artifacts stay under ``--out-dir``
(default ``dist/release-check``, git-ignored).

Usage:
    python3 scripts/release-check.py [--full] [--out-dir DIR]
                                     [--keep-work] [--python X.Y]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHAIN = [
    "spanstack",
    "spanstack-core",
    "spanstack-http",
    "spanstack-routing",
    "spanstack-mvc",
    "spanstack-cli",
]
REPO_URL = "https://github.com/zaydsafi/spanstack"


class CheckError(RuntimeError):
    pass


def step(message: str) -> None:
    print(f"\n==> {message}", flush=True)


def run(
    argv: list[str], *, cwd: Path | None = None, check: bool = True, timeout: int = 600
) -> subprocess.CompletedProcess[str]:
    print(f"$ {' '.join(argv)}", flush=True)
    result = subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr)
    if check and result.returncode != 0:
        raise CheckError(f"command failed ({result.returncode}): {' '.join(argv)}")
    return result


def find_uv() -> str:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    if not Path(uv).exists():
        raise CheckError("uv not found on PATH or in ~/.local/bin")
    return uv


def load_manifests() -> dict[str, dict]:
    """{distribution name: pyproject [project] table} for root + packages."""
    manifests: dict[str, dict] = {}
    paths = [ROOT / "pyproject.toml"] + sorted((ROOT / "packages").glob("*/pyproject.toml"))
    for path in paths:
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        manifests[project["name"]] = project
    return manifests


def req_name(requirement: str) -> str:
    return re.split(r"[\[<>=!~; ]", requirement.strip(), maxsplit=1)[0].lower()


def dependency_closure(
    manifests: dict[str, dict], roots: list[str], extras: dict[str, list[str]] | None = None
) -> list[str]:
    """Workspace packages reachable from roots (plus named extras)."""
    seen: list[str] = []
    stack = list(roots)
    extras = extras or {}
    while stack:
        name = stack.pop()
        if name in seen or name not in manifests:
            continue
        seen.append(name)
        stack.extend(req_name(d) for d in manifests[name].get("dependencies", []))
        optional = manifests[name].get("optional-dependencies", {})
        for extra in extras.get(name, []):
            for dep in optional.get(extra, []):
                dep_name, _, dep_extras = dep.partition("[")
                stack.append(dep_name.strip())
                if dep_extras:
                    inner = dep_extras.rstrip("]").split(",")
                    extras.setdefault(dep_name.strip(), []).extend(
                        e.strip() for e in inner if e.strip()
                    )
    return sorted(seen)


def build_packages(
    uv: str, names: list[str], wheels_dir: Path, sdists_dir: Path
) -> dict[str, dict[str, Path]]:
    """uv build each package; return {name: {'wheel': path, 'sdist': path}}."""
    built: dict[str, dict[str, Path]] = {}
    with tempfile.TemporaryDirectory(prefix="spanstack-build-") as tmp:
        for name in names:
            out = Path(tmp) / name
            run([uv, "build", "--package", name, "--out-dir", str(out)], cwd=ROOT)
            wheels = sorted(out.glob("*.whl"))
            sdists = sorted(out.glob("*.tar.gz"))
            if len(wheels) != 1 or len(sdists) != 1:
                raise CheckError(
                    f"{name}: expected 1 wheel + 1 sdist, got {[p.name for p in wheels + sdists]}"
                )
            wheel_dest = wheels_dir / wheels[0].name
            sdist_dest = sdists_dir / sdists[0].name
            shutil.copy2(wheels[0], wheel_dest)
            shutil.copy2(sdists[0], sdist_dest)
            built[name] = {"wheel": wheel_dest, "sdist": sdist_dest}
    return built


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_metadata(text: str) -> dict[str, list[str]]:
    message = Parser().parsestr(text)
    metadata: dict[str, list[str]] = {}
    for key, value in message.items():
        metadata.setdefault(key, []).append(value)
    return metadata


def check_metadata(
    name: str, metadata: dict[str, list[str]], manifests: dict[str, dict], *, strict: bool
) -> None:
    def one(key: str) -> str:
        values = metadata.get(key, [])
        return values[0] if values else ""

    if one("Name").lower().replace("_", "-") != name:
        raise CheckError(f"{name}: METADATA Name is {one('Name')!r}")
    expected_version = manifests[name]["version"]
    if one("Version") != expected_version:
        raise CheckError(f"{name}: METADATA Version {one('Version')!r} != {expected_version!r}")
    if not strict:
        return
    problems = []
    if one("License-Expression") != "MIT" and "MIT" not in one("License"):
        problems.append("license is not MIT")
    if not any("LICENSE" in v for v in metadata.get("License-File", [])):
        problems.append("no License-File")
    if one("Description-Content-Type") != "text/markdown":
        problems.append("readme is not text/markdown")
    if "Salahuddin Safi" not in one("Author"):
        problems.append(f"author is {one('Author')!r}")
    urls = " ".join(metadata.get("Project-URL", []))
    if REPO_URL not in urls:
        problems.append(f"project URLs lack {REPO_URL}: {urls!r}")
    if not metadata.get("Classifier"):
        problems.append("no classifiers")
    if not one("Keywords"):
        problems.append("no keywords")
    if problems:
        raise CheckError(f"{name}: metadata problems: {'; '.join(problems)}")


# Files that must be inside specific wheels (data files hatchling could drop).
REQUIRED_WHEEL_FILES = {
    "spanstack": ["spanstack/__init__.py"],
    "spanstack-core": ["spanstack_core/__init__.py", "spanstack_core/views/errors/debug.spans"],
    "spanstack-http": ["spanstack_http/__init__.py"],
    "spanstack-routing": ["spanstack_routing/__init__.py"],
    "spanstack-mvc": [
        "spanstack_mvc/__init__.py",
        "spanstack_mvc/views/welcome.spans",
        "spanstack_mvc/views/layouts/app.spans",
    ],
    "spanstack-cli": [
        "spanstack_cli/__init__.py",
        "spanstack_cli/main.py",
        "spanstack_cli/generator.py",
    ],
}


def inspect_wheel(name: str, wheel: Path, manifests: dict[str, dict]) -> dict:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        dist_info = [n for n in names if n.endswith(".dist-info/METADATA")]
        if len(dist_info) != 1:
            raise CheckError(f"{name}: wheel has {len(dist_info)} METADATA files")
        metadata = parse_metadata(archive.read(dist_info[0]).decode("utf-8"))
        entry_points = ""
        ep_names = [n for n in names if n.endswith(".dist-info/entry_points.txt")]
        if ep_names:
            entry_points = archive.read(ep_names[0]).decode("utf-8")
    check_metadata(name, metadata, manifests, strict=name in CHAIN)
    # app_templates/files/**/tests/*.tmpl are shipped template payload, not leaks.
    leaked = [
        n
        for n in names
        if "__pycache__" in n
        or n.endswith(".pyc")
        or ("/tests/" in n and "/app_templates/" not in n)
    ]
    if leaked:
        raise CheckError(f"{name}: wheel leaks build/test files: {leaked[:5]}")
    for required in REQUIRED_WHEEL_FILES.get(name, []):
        if required not in names:
            raise CheckError(f"{name}: wheel is missing {required}")
    if name == "spanstack-cli":
        templates = {
            n.split("/app_templates/files/", 1)[1] for n in names if "/app_templates/files/" in n
        }
        source_dir = ROOT / "packages/spanstack-cli/src/spanstack_cli/app_templates/files"
        source_templates = {
            str(path.relative_to(source_dir)) for path in source_dir.rglob("*") if path.is_file()
        }
        if templates != source_templates:
            raise CheckError(
                "spanstack-cli: wheel app templates differ from source: "
                f"missing={sorted(source_templates - templates)} "
                f"extra={sorted(templates - source_templates)}"
            )
        if "spanstack = spanstack_cli.main:main" not in entry_points:
            raise CheckError("spanstack-cli: console entry point missing/wrong")
    return {"files": len(names), "metadata": metadata}


def inspect_sdist(name: str, sdist: Path, manifests: dict[str, dict]) -> dict:
    with tarfile.open(sdist, "r:gz") as archive:
        names = archive.getnames()
        pkg_info = [n for n in names if n.endswith("/PKG-INFO")]
        if len(pkg_info) != 1:
            raise CheckError(f"{name}: sdist has {len(pkg_info)} PKG-INFO files")
        extracted = archive.extractfile(pkg_info[0])
        if extracted is None:
            raise CheckError(f"{name}: cannot read PKG-INFO")
        metadata = parse_metadata(extracted.read().decode("utf-8"))
    check_metadata(name, metadata, manifests, strict=name in CHAIN)
    leaked = [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
    if leaked:
        raise CheckError(f"{name}: sdist leaks bytecode: {leaked[:5]}")
    if name == "spanstack" and len(names) > 20:
        raise CheckError(f"spanstack: root sdist has {len(names)} files (monorepo leak?)")
    if name in CHAIN:
        for required in ("/pyproject.toml", "/README.md", "/LICENSE"):
            if not any(n.endswith(required) for n in names):
                raise CheckError(f"{name}: sdist is missing {required}")
    return {"files": len(names)}


def write_checksums_and_sbom(
    out_dir: Path, built: dict[str, dict[str, Path]], manifests: dict[str, dict]
) -> None:
    lines = []
    for name in sorted(built):
        for kind in ("wheel", "sdist"):
            path = built[name][kind]
            lines.append(f"{sha256(path)}  {path.relative_to(out_dir)}")
    (out_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Verify what we just wrote.
    for line in lines:
        digest, rel = line.split("  ", 1)
        if sha256(out_dir / rel) != digest:
            raise CheckError(f"SHA256SUMS verification failed for {rel}")

    packages = []
    relationships = []
    for name in sorted(built):
        version = manifests[name]["version"]
        wheel = built[name]["wheel"]
        packages.append(
            {
                "SPDXID": f"SPDXRef-Package-{name}",
                "name": name,
                "versionInfo": version,
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": False,
                "licenseConcluded": "MIT",
                "licenseDeclared": "MIT",
                "supplier": "Person: Salahuddin Safi",
                "checksums": [{"algorithm": "SHA256", "checksumValue": sha256(wheel)}],
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": f"pkg:pypi/{name}@{version}",
                    }
                ],
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-DOCUMENT",
                "relationshipType": "DESCRIBES",
                "relatedSpdxElement": f"SPDXRef-Package-{name}",
            }
        )
        for dep in manifests[name].get("dependencies", []):
            dep_name = req_name(dep)
            if dep_name in built:
                relationships.append(
                    {
                        "spdxElementId": f"SPDXRef-Package-{name}",
                        "relationshipType": "DEPENDS_ON",
                        "relatedSpdxElement": f"SPDXRef-Package-{dep_name}",
                    }
                )
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "spanstack-release-check",
        "documentNamespace": f"{REPO_URL}/sbom/release-check",
        "creationInfo": {
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "creators": ["Tool: scripts/release-check.py"],
        },
        "packages": packages,
        "relationships": relationships,
    }
    (out_dir / "sbom.spdx.json").write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def smoke_install(
    uv: str,
    wheels_dir: Path,
    work: Path,
    requirement: str,
    *,
    full: bool,
    default_closure: list[str],
    python: str | None,
) -> None:
    venv = work / ("venv-full" if full else "venv")
    argv = [uv, "venv", str(venv)]
    if python:
        argv += ["--python", python]
    run(argv)
    venv_python = venv / "bin" / "python"
    cli = venv / "bin" / "spanstack"
    run(
        [
            uv,
            "pip",
            "install",
            "--python",
            str(venv_python),
            "--no-index",
            "--find-links",
            str(wheels_dir),
            requirement,
        ]
    )

    step(f"smoke ({requirement}): --version / --help / imports")
    version = run([str(cli), "--version"]).stdout.strip()
    if not version.startswith("spanstack "):
        raise CheckError(f"unexpected --version output: {version!r}")
    help_text = run([str(cli), "--help"]).stdout
    for command in ("new", "dev", "doctor", "routes"):
        if command not in help_text:
            raise CheckError(f"--help does not mention {command!r}")
    imports = (
        "import spanstack, spanstack_core, spanstack_http, "
        "spanstack_routing, spanstack_mvc, spanstack_cli; "
        "print(spanstack.__version__)"
    )
    run([str(venv_python), "-c", imports])

    step(f"smoke ({requirement}): doctor")
    doctor = run([str(cli), "doctor"], check=False)
    missing = re.findall(r"^\s+(spanstack_\w+)\s*MISSING", doctor.stdout, re.M)
    module_of = {name: name.replace("-", "_") for name in default_closure}
    wrongly_missing = [m for m in missing if m in module_of.values()]
    if wrongly_missing:
        raise CheckError(f"doctor: default-install packages missing: {wrongly_missing}")
    if full:
        if doctor.returncode != 0 or missing:
            raise CheckError(
                f"doctor must pass on spanstack[full]; exit={doctor.returncode} missing={missing}"
            )
        print("doctor: OK on full install (all 82 packages present)")
    else:
        # Expected: doctor audits all 82 ecosystem packages; the small
        # default install intentionally omits the optional ones.
        if doctor.returncode == 0:
            print("doctor: OK (unexpectedly complete default install)")
        else:
            print(
                f"doctor: exit {doctor.returncode} with {len(missing)} optional "
                "ecosystem packages MISSING, as expected on the small "
                "default install (install spanstack[full] for doctor OK)"
            )

    if full:
        return
    step("smoke: spanstack new (MVC app) + dev server")
    app_parent = work / "apps"
    app_parent.mkdir(parents=True)
    run([str(cli), "new", "smoke-app", "--directory", str(app_parent)])
    app_dir = app_parent / "smoke-app"
    for required in (
        "app/main.py",
        "app/controllers/home_controller.py",
        "app/models/post.py",
        "routes/web.py",
        "app/views/welcome.spans",
        "pyproject.toml",
    ):
        if not (app_dir / required).is_file():
            raise CheckError(f"generated MVC app is missing {required}")

    port = free_port()
    print(f"$ spanstack dev --app app.main:app --host 127.0.0.1 --port {port}")
    server = subprocess.Popen(
        [str(cli), "dev", "--app", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=app_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.time() + 30
        body = ""
        while time.time() < deadline:
            if server.poll() is not None:
                output = server.stdout.read() if server.stdout else ""
                raise CheckError(f"dev server exited early:\n{output}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as response:
                    body = response.read().decode("utf-8", "replace")
                    status = response.status
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise CheckError("dev server did not answer within 30s")
        if status != 200 or "Spanstack" not in body:
            raise CheckError(f"dev server GET / -> {status}, body: {body[:200]!r}")
        print(f"dev server GET / -> 200 ({len(body)} bytes, contains 'Spanstack')")
    finally:
        os.killpg(server.pid, signal.SIGTERM)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid, signal.SIGKILL)
            server.wait(timeout=10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "dist" / "release-check"),
        help="artifact directory (default: dist/release-check)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="also build all 82 packages, install spanstack[full] "
        "in a second clean venv and require doctor to pass",
    )
    parser.add_argument(
        "--keep-work", action="store_true", help="keep the temporary venv/app work directory"
    )
    parser.add_argument("--python", help="Python version/path for the clean venvs")
    args = parser.parse_args(argv)

    uv = find_uv()
    manifests = load_manifests()
    default_closure = dependency_closure(manifests, ["spanstack"])
    to_build = sorted(manifests) if args.full else default_closure
    out_dir = Path(args.out_dir).resolve()
    wheels_dir, sdists_dir = out_dir / "wheels", out_dir / "sdists"
    for directory in (wheels_dir, sdists_dir):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)

    step(
        f"building {len(to_build)} packages with uv build "
        f"({'full ecosystem' if args.full else 'default chain closure'}): " + ", ".join(to_build)
    )
    built = build_packages(uv, to_build, wheels_dir, sdists_dir)

    step("inspecting wheels and sdists")
    for name in to_build:
        wheel_info = inspect_wheel(name, built[name]["wheel"], manifests)
        sdist_info = inspect_sdist(name, built[name]["sdist"], manifests)
        print(
            f"  {name:<24} wheel {wheel_info['files']:>4} files  "
            f"sdist {sdist_info['files']:>4} files  "
            f"{built[name]['wheel'].name}"
        )

    step("writing SHA256SUMS and SBOM")
    write_checksums_and_sbom(out_dir, built, manifests)
    print(f"  {out_dir / 'SHA256SUMS'}")
    print(f"  {out_dir / 'sbom.spdx.json'}")

    work = Path(tempfile.mkdtemp(prefix="spanstack-release-check-"))
    try:
        step("clean venv install from wheels only: spanstack (default chain)")
        smoke_install(
            uv,
            wheels_dir,
            work,
            "spanstack",
            full=False,
            default_closure=default_closure,
            python=args.python,
        )
        if args.full:
            step("clean venv install from wheels only: spanstack[full]")
            smoke_install(
                uv,
                wheels_dir,
                work,
                "spanstack[full]",
                full=True,
                default_closure=default_closure,
                python=args.python,
            )
    finally:
        if args.keep_work:
            print(f"work directory kept at {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)

    step("release check PASSED")
    print(
        f"artifacts: {out_dir} ({len(built)} wheels + {len(built)} sdists, "
        "SHA256SUMS, sbom.spdx.json); nothing published"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CheckError as exc:
        print(f"\nrelease check FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
