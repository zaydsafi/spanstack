# Registry client: publish / search / install / list / update / remove.
#
# The registry argument is either an http(s) URL or a local directory
# (plain path or ``file://``) — the local transport talks to a
# RegistryStore directly, which is how private/offline registries and
# tests work without a server.
#
# Installs resolve dependencies (semver ranges, highest satisfying
# version, conflict report on failure), verify SHA-256 checksum and —
# when a signing key is configured — the HMAC signature, extract safely
# into ``<project>/plugins/<name>`` and record everything in
# ``<project>/spanstack-lock.json``.  A failed install rolls back files it
# created and restores the previous lockfile.
from __future__ import annotations

import base64
import io
import json
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from spanstack_registry import signing
from spanstack_registry.store import RegistryError, RegistryStore
from spanstack_registry.version import Version, satisfies

__all__ = [
    "ConflictError",
    "RegistryClient",
    "build_artifact",
    "package_install",
    "package_list",
    "package_publish",
    "package_remove",
    "package_search",
    "package_update",
    "read_lockfile",
    "resolve_dependencies",
]

LOCKFILE_NAME = "spanstack-lock.json"
_IGNORE_DIRS = {"__pycache__", ".git", ".spanstack"}


class ConflictError(RegistryError):
    """Dependency resolution failed; ``conflicts`` explains why."""

    def __init__(self, conflicts: list[str]) -> None:
        self.conflicts = conflicts
        super().__init__("dependency conflict: " + "; ".join(conflicts), status=409)


def build_artifact(source: Path | str) -> tuple[bytes, dict[str, Any], str]:
    """Zip a plugin directory (or read a .zip) -> (bytes, metadata, filename).

    Metadata comes from plugin.json/plugin.toml in the root; README.md
    text is attached as ``readme`` when present."""
    path = Path(source)
    if path.is_file() and zipfile.is_zipfile(path):
        data = path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            names = bundle.namelist()
            manifest_name = next(
                (
                    n
                    for n in names
                    if Path(n).name in ("plugin.json", "plugin.toml") and len(Path(n).parts) <= 2
                ),
                None,
            )
            if manifest_name is None:
                raise RegistryError(f"no plugin.json/plugin.toml in {path}", status=422)
            metadata = _parse_manifest_bytes(bundle.read(manifest_name), manifest_name)
            readme_name = next(
                (
                    n
                    for n in names
                    if Path(n).name.lower() == "readme.md" and len(Path(n).parts) <= 2
                ),
                None,
            )
            if readme_name:
                metadata.setdefault("readme", bundle.read(readme_name).decode("utf-8", "replace"))
        return data, metadata, path.name
    if not path.is_dir():
        raise RegistryError(f"package source not found: {path}", status=404)
    manifest_path = next(
        (path / name for name in ("plugin.json", "plugin.toml") if (path / name).is_file()),
        None,
    )
    if manifest_path is None:
        raise RegistryError(f"no plugin.json/plugin.toml in {path}", status=422)
    metadata = _parse_manifest_bytes(manifest_path.read_bytes(), manifest_path.name)
    readme = path / "README.md"
    if readme.is_file():
        metadata.setdefault("readme", readme.read_text(encoding="utf-8", errors="replace"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted(path.rglob("*")):
            if file.is_dir() or _IGNORE_DIRS & set(file.relative_to(path).parts):
                continue
            if file.suffix == ".pyc":
                continue
            info = zipfile.ZipInfo(str(file.relative_to(path)))
            info.date_time = (1980, 1, 1, 0, 0, 0)  # reproducible bytes
            bundle.writestr(info, file.read_bytes())
    filename = f"{metadata.get('name', path.name)}-{metadata.get('version', '0.0.0')}.zip"
    return buffer.getvalue(), metadata, filename


def _parse_manifest_bytes(data: bytes, filename: str) -> dict[str, Any]:
    try:
        if filename.endswith(".toml"):
            import tomllib

            parsed = tomllib.loads(data.decode("utf-8"))
            if isinstance(parsed.get("plugin"), dict) and "name" not in parsed:
                parsed = {**parsed["plugin"], **{k: v for k, v in parsed.items() if k != "plugin"}}
            return dict(parsed)
        return dict(json.loads(data.decode("utf-8")))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RegistryError(f"cannot parse {filename}: {exc}", status=422) from exc


def resolve_dependencies(
    available: dict[str, list[dict[str, Any]]],
    requirements: dict[str, str],
) -> dict[str, str]:
    """Pick the highest version satisfying every constraint, transitively.

    ``available`` maps name -> version records (with ``dependencies`` and
    ``yanked``).  Raises ConflictError with a human-readable report when
    no assignment works."""
    constraints: dict[str, list[tuple[str, str]]] = {
        name: [("root", range_text)] for name, range_text in requirements.items()
    }
    chosen: dict[str, str] = {}
    queue = list(requirements)
    conflicts: list[str] = []
    while queue:
        name = queue.pop(0)
        records = [r for r in available.get(name, []) if not r.get("yanked")]
        if not records:
            conflicts.append(f"{name}: not found in registry (or all versions yanked)")
            continue
        wanted = constraints.get(name, [])
        candidates = [
            r
            for r in records
            if all(satisfies(r["version"], range_text) for _src, range_text in wanted)
        ]
        if not candidates:
            detail = ", ".join(f"{src} wants {rng}" for src, rng in wanted)
            have = ", ".join(sorted((r["version"] for r in records), reverse=True))
            conflicts.append(f"{name}: no version satisfies [{detail}] (available: {have})")
            continue
        best = max(candidates, key=lambda r: Version.parse(r["version"]))
        if chosen.get(name) == best["version"]:
            continue
        chosen[name] = best["version"]
        for dep_name, dep_range in (best.get("dependencies") or {}).items():
            entry = (f"{name}@{best['version']}", str(dep_range))
            known = constraints.setdefault(dep_name, [])
            if entry not in known:
                known.append(entry)
                queue.append(dep_name)
    if conflicts:
        raise ConflictError(conflicts)
    return chosen


def read_lockfile(project_dir: Path | str) -> dict[str, Any]:
    path = Path(project_dir) / LOCKFILE_NAME
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("packages"), dict):
                return data
        except ValueError:
            pass
    return {"lockfile_version": 1, "packages": {}}


def _write_lockfile(project_dir: Path, lock: dict[str, Any]) -> None:
    project_dir.mkdir(parents=True, exist_ok=True)
    path = project_dir / LOCKFILE_NAME
    fd, tmp_name = tempfile.mkstemp(dir=project_dir, prefix="spanstack-lock", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as handle:
            json.dump(lock, handle, indent=2, sort_keys=True)
            handle.write("\n")
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


class RegistryClient:
    """Client for one registry (URL or local directory)."""

    def __init__(
        self,
        registry: str | Path | None,
        api_key: str | None = None,
        signing_key: str | bytes | None = None,
        timeout: float = 30.0,
    ) -> None:
        text = str(registry) if registry is not None else ""
        self.api_key = api_key
        self.signing_key = signing_key
        self.timeout = timeout
        self.base_url: str | None = None
        self.store: RegistryStore | None = None
        if not text:
            # Project-only operations (list/remove) need no registry.
            self.registry_id = ""
        elif text.startswith(("http://", "https://")):
            self.base_url = text.rstrip("/")
            self.registry_id = self.base_url
        else:
            local = text[7:] if text.startswith("file://") else text
            self.store = RegistryStore(Path(local).expanduser())
            self.registry_id = str(Path(local).expanduser())

    # -- transport --------------------------------------------------------------
    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, bytes, dict[str, str]]:
        assert self.base_url is not None
        url = self.base_url + path
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self.api_key:
            request.add_header("X-API-Key", self.api_key)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return (
                    response.status,
                    response.read(),
                    {k.lower(): v for k, v in response.headers.items()},
                )
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                message = json.loads(body).get("error", body.decode("utf-8", "replace"))
            except ValueError:
                message = body.decode("utf-8", "replace")
            raise RegistryError(str(message), status=exc.code) from exc
        except urllib.error.URLError as exc:
            raise RegistryError(f"cannot reach registry {self.base_url}: {exc}") from exc

    def _json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        _status, body, _headers = self._request(method, path, payload)
        return json.loads(body or b"{}")

    # -- registry operations --------------------------------------------------------
    def publish(self, source: Path | str) -> dict[str, Any]:
        artifact, metadata, filename = build_artifact(source)
        metadata["checksum"] = signing.checksum(artifact)
        if self.signing_key:
            metadata["signature"] = signing.sign(
                str(metadata["name"]), str(metadata["version"]), artifact, self.signing_key
            )
        if self.store is not None:
            return self.store.publish(
                metadata, artifact, filename=filename, signing_key=self.signing_key
            )
        result = self._json(
            "POST",
            "/registry/packages",
            {
                "metadata": metadata,
                "artifact_base64": base64.b64encode(artifact).decode(),
                "filename": filename,
            },
        )
        return result["package"]

    def yank(self, name: str, version: str, reason: str = "") -> dict[str, Any]:
        if self.store is not None:
            return self.store.yank(name, version, reason)
        return self._json("POST", f"/registry/packages/{name}/{version}/yank", {"reason": reason})[
            "package"
        ]

    def search(self, query: str = "", category: str | None = None) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.search(query, category)
        params = urllib.parse.urlencode(
            {k: v for k, v in {"q": query, "category": category}.items() if v}
        )
        return self._json("GET", f"/registry/search?{params}")["packages"]

    def detail(self, name: str) -> dict[str, Any]:
        if self.store is not None:
            return self.store.detail(name)
        return self._json("GET", f"/registry/packages/{name}")["package"]

    def versions(self, name: str) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.versions(name, include_yanked=True)
        return self._json("GET", f"/registry/packages/{name}/versions")["versions"]

    def download(self, name: str, version: str) -> tuple[bytes, dict[str, Any]]:
        if self.store is not None:
            return self.store.download(name, version)
        record = self._json("GET", f"/registry/packages/{name}/{version}")["package"]
        _status, data, _headers = self._request(
            "GET", f"/registry/packages/{name}/{version}/download"
        )
        return data, record

    def stats(self) -> dict[str, Any]:
        if self.store is not None:
            return self.store.stats()
        return self._json("GET", "/registry/stats")

    # -- project operations -----------------------------------------------------------
    def _available_for(self, requirements: dict[str, str]) -> dict[str, list[dict]]:
        """Fetch version lists transitively for resolution."""
        available: dict[str, list[dict]] = {}
        queue = list(requirements)
        while queue:
            name = queue.pop(0)
            if name in available:
                continue
            try:
                records = self.versions(name)
            except RegistryError:
                records = []
            available[name] = records
            for record in records:
                for dep in record.get("dependencies") or {}:
                    if dep not in available:
                        queue.append(dep)
        return available

    def install(
        self,
        name: str,
        project_dir: Path | str,
        version_range: str | None = None,
        enable: bool = False,
        granted_permissions: set[str] | None = None,
    ) -> dict[str, Any]:
        """Install ``name`` (+ dependencies) into ``<project>/plugins``.

        Returns ``{"installed": {name: version, ...}, "lockfile": path}``.
        With ``enable=True`` the plugin is enabled via spanstack-plugins
        (lazy import; clear error when that package is not installed)."""
        project = Path(project_dir)
        requirements = {name: version_range or "*"}
        available = self._available_for(requirements)
        resolved = resolve_dependencies(available, requirements)
        plugins_dir = project / "plugins"
        plugins_dir.mkdir(parents=True, exist_ok=True)
        previous_lock = read_lockfile(project)
        lock = json.loads(json.dumps(previous_lock))  # deep copy
        created: list[Path] = []
        replaced: list[tuple[Path, Path]] = []  # (destination, backup)
        staging = Path(tempfile.mkdtemp(dir=plugins_dir, prefix=".install-"))
        try:
            for package_name, version in sorted(resolved.items()):
                data, record = self.download(package_name, version)
                if not signing.verify_checksum(data, record.get("checksum")):
                    raise RegistryError(
                        f"checksum mismatch for {package_name} {version}; refusing install",
                        status=422,
                    )
                signature = record.get("signature")
                if self.signing_key and not signing.verify(
                    package_name, version, data, signature, self.signing_key
                ):
                    raise RegistryError(
                        f"signature verification failed for "
                        f"{package_name} {version}; refusing install",
                        status=422,
                    )
                extracted = staging / package_name
                extracted.mkdir(parents=True)
                _safe_extract_bytes(data, extracted)
                root = _plugin_root(extracted)
                destination = plugins_dir / package_name
                if destination.exists():
                    backup = staging / f"backup-{package_name}"
                    shutil.move(str(destination), str(backup))
                    replaced.append((destination, backup))
                else:
                    created.append(destination)
                shutil.move(str(root), str(destination))
                lock["packages"][package_name] = {
                    "version": version,
                    "requested": requirements.get(package_name, "*"),
                    "checksum": record.get("checksum"),
                    "signature": signature,
                    "dependencies": record.get("dependencies") or {},
                    "registry": self.registry_id,
                    "installed_at": datetime.now(UTC).isoformat(),
                }
            lock["generated_at"] = datetime.now(UTC).isoformat()
            _write_lockfile(project, lock)
            if enable:
                self._enable(project, name, granted_permissions)
        except BaseException:
            for destination in created:
                shutil.rmtree(destination, ignore_errors=True)
            for destination, backup in replaced:
                shutil.rmtree(destination, ignore_errors=True)
                if backup.exists():
                    shutil.move(str(backup), str(destination))
            _write_lockfile(project, previous_lock)
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return {"installed": resolved, "lockfile": str(project / LOCKFILE_NAME)}

    def _enable(self, project: Path, name: str, granted_permissions: set[str] | None) -> None:
        try:
            from spanstack_plugins import PluginManager
        except ImportError as exc:
            raise RegistryError(
                "enable=True needs the spanstack-plugins package installed", status=501
            ) from exc
        manager = PluginManager(project, granted_permissions=granted_permissions)
        manager.register_installed(name, source=self.registry_id)
        manager.enable(name)

    def list_installed(self, project_dir: Path | str) -> list[dict[str, Any]]:
        lock = read_lockfile(project_dir)
        return [{"name": name, **entry} for name, entry in sorted(lock["packages"].items())]

    def updates(self, project_dir: Path | str) -> list[dict[str, Any]]:
        installed = {entry["name"]: entry["version"] for entry in self.list_installed(project_dir)}
        updates = []
        for name, current in sorted(installed.items()):
            try:
                records = [r for r in self.versions(name) if not r.get("yanked")]
            except RegistryError:
                continue
            if not records:
                continue
            latest = max(records, key=lambda r: Version.parse(r["version"]))
            if Version.parse(latest["version"]) > Version.parse(current):
                updates.append({"name": name, "installed": current, "latest": latest["version"]})
        return updates

    def update(self, project_dir: Path | str, name: str | None = None) -> dict[str, Any]:
        """Update one package (or all) to the newest allowed version."""
        targets = [name] if name else [e["name"] for e in self.list_installed(project_dir)]
        if not targets:
            return {"updated": {}, "lockfile": str(Path(project_dir) / LOCKFILE_NAME)}
        lock = read_lockfile(project_dir)
        updated: dict[str, str] = {}
        for target in targets:
            entry = lock["packages"].get(target)
            if entry is None:
                raise RegistryError(f"package {target!r} is not installed", status=404)
            result = self.install(target, project_dir, version_range=entry.get("requested") or "*")
            updated.update(result["installed"])
            lock = read_lockfile(project_dir)
        return {"updated": updated, "lockfile": str(Path(project_dir) / LOCKFILE_NAME)}

    def remove(self, name: str, project_dir: Path | str) -> dict[str, Any]:
        project = Path(project_dir)
        lock = read_lockfile(project)
        if name not in lock["packages"]:
            raise RegistryError(f"package {name!r} is not installed", status=404)
        dependents = [
            other
            for other, entry in lock["packages"].items()
            if other != name and name in (entry.get("dependencies") or {})
        ]
        if dependents:
            raise RegistryError(
                f"cannot remove {name}: required by {', '.join(sorted(dependents))}",
                status=409,
            )
        removed = lock["packages"].pop(name)
        shutil.rmtree(project / "plugins" / name, ignore_errors=True)
        _write_lockfile(project, lock)
        return {"name": name, "version": removed.get("version"), "removed": True}


def _safe_extract_bytes(data: bytes, target: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        for info in bundle.infolist():
            destination = (target / info.filename).resolve()
            if target.resolve() not in destination.parents and destination != target.resolve():
                raise RegistryError(
                    f"unsafe path in package archive: {info.filename!r}", status=422
                )
        bundle.extractall(target)


def _plugin_root(extracted: Path) -> Path:
    if (extracted / "plugin.json").is_file() or (extracted / "plugin.toml").is_file():
        return extracted
    children = [c for c in extracted.iterdir() if c.is_dir()]
    wrapped = [
        c for c in children if (c / "plugin.json").is_file() or (c / "plugin.toml").is_file()
    ]
    if len(wrapped) == 1:
        return wrapped[0]
    raise RegistryError("package archive has no plugin.json/plugin.toml", status=422)


# -- CLI-friendly helpers (parent wires `spanstack package ...`) -------------------


def package_publish(
    registry: str | Path,
    source: Path | str,
    api_key: str | None = None,
    signing_key: str | bytes | None = None,
) -> dict[str, Any]:
    """``spanstack package publish <path> --registry <url|dir>``."""
    return RegistryClient(registry, api_key=api_key, signing_key=signing_key).publish(source)


def package_search(
    registry: str | Path, query: str = "", category: str | None = None
) -> list[dict[str, Any]]:
    """``spanstack package search [query] [--category X]``."""
    return RegistryClient(registry).search(query, category)


def package_install(
    registry: str | Path,
    name: str,
    project_dir: Path | str = ".",
    version_range: str | None = None,
    enable: bool = False,
    signing_key: str | bytes | None = None,
) -> dict[str, Any]:
    """``spanstack package install <name> [range]`` into the project."""
    client = RegistryClient(registry, signing_key=signing_key)
    return client.install(name, project_dir, version_range=version_range, enable=enable)


def package_list(project_dir: Path | str = ".") -> list[dict[str, Any]]:
    """``spanstack package list``: lockfile contents (no registry needed)."""
    lock = read_lockfile(project_dir)
    return [{"name": n, **e} for n, e in sorted(lock["packages"].items())]


def package_update(
    registry: str | Path, project_dir: Path | str = ".", name: str | None = None
) -> dict[str, Any]:
    """``spanstack package update [name]``."""
    return RegistryClient(registry).update(project_dir, name)


def package_remove(name: str, project_dir: Path | str = ".") -> dict[str, Any]:
    """``spanstack package remove <name>``."""
    return RegistryClient(None).remove(name, project_dir)
