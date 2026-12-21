# VisualService: workspace-confined project storage (Milestone 8).
#
# Layout under ``<workspace>/.spanstack/visual/``::
#
#     projects/<id>.json          project documents
#     history/<id>/<version>.json version snapshots (capped)
#     assets/<file>               uploaded images
#     components.json             shared custom components
#     themes.json                 shared custom themes
#     generated/<id>/<target>/    default code-generation output
#
# Every path is confined to the workspace (ids sanitized, output dirs
# resolved inside the root, zip entries checked for zip-slip), assets
# are validated by extension + size + magic bytes, and saves autosave
# a history snapshot.
from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from spanstack_visual.codegen import generate, write_generated
from spanstack_visual.components import list_blocks, list_components
from spanstack_visual.errors import VisualError
from spanstack_visual.model import (
    apply_patch,
    blank_page,
    make_snapshot,
    new_project,
    sanitize_project_id,
    validate_project,
    validate_theme,
)
from spanstack_visual.sanitize import slugify
from spanstack_visual.themes import get_preset_theme, list_preset_themes

HISTORY_CAP = 50
MAX_ASSET_BYTES = 5 * 1024 * 1024
MAX_IMPORT_BYTES = 20 * 1024 * 1024
_ASSET_TYPES = {
    ".png": (b"\x89PNG\r\n\x1a\n", "image/png"),
    ".jpg": (b"\xff\xd8\xff", "image/jpeg"),
    ".jpeg": (b"\xff\xd8\xff", "image/jpeg"),
    ".gif": (b"GIF8", "image/gif"),
    ".webp": (b"RIFF", "image/webp"),
    ".svg": (b"<", "image/svg+xml"),
    ".ico": (b"\x00\x00\x01\x00", "image/x-icon"),
}
_VERSION_RE = re.compile(r"^[0-9]{8}T[0-9]{12}$")


class VisualService:
    """Project/page/history/asset/theme operations for one workspace."""

    def __init__(self, workspace_root: Path | str) -> None:
        self.root = Path(workspace_root).resolve()
        self.base = self.root / ".spanstack" / "visual"
        self.projects_dir = self.base / "projects"
        self.history_dir = self.base / "history"
        self.assets_dir = self.base / "assets"

    # -- confinement helpers ---------------------------------------------------
    def _confined(self, path: Path) -> Path:
        resolved = path.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise VisualError(f"path escapes the workspace: {path}", status=400)
        return resolved

    def _project_path(self, project_id: str) -> Path:
        return self.projects_dir / f"{sanitize_project_id(project_id)}.json"

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def _read_json(self, path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise VisualError(f"cannot read {path.name}: {exc}", status=500) from exc

    # -- library -----------------------------------------------------------------
    def library(self) -> dict[str, Any]:
        return {
            "components": list_components(),
            "blocks": list_blocks(),
            "themes": list_preset_themes() + self.list_shared_themes(),
            "customComponents": self.list_shared_components(),
        }

    # -- projects ------------------------------------------------------------------
    def list_projects(self) -> list[dict[str, Any]]:
        projects = []
        if self.projects_dir.is_dir():
            for path in sorted(self.projects_dir.glob("*.json")):
                try:
                    document = validate_project(self._read_json(path))
                except VisualError:
                    continue
                projects.append(
                    {
                        "id": document["id"],
                        "name": document["name"],
                        "pages": [
                            {"id": p["id"], "name": p["name"], "route": p["route"]}
                            for p in document["pages"]
                        ],
                        "updatedAt": datetime.fromtimestamp(
                            path.stat().st_mtime, tz=UTC
                        ).isoformat(),
                    }
                )
        return projects

    def create_project(
        self, name: str, template: str = "blank", project_id: str | None = None
    ) -> dict[str, Any]:
        if not str(name or "").strip():
            raise VisualError("project name is required")
        document = new_project(str(name), template, project_id)
        if self._project_path(document["id"]).exists():
            raise VisualError(f"project already exists: {document['id']!r}", status=409)
        self._write_json(self._project_path(document["id"]), document)
        self._snapshot(document, name="created")
        return document

    def get_project(self, project_id: str) -> dict[str, Any]:
        path = self._project_path(project_id)
        if not path.is_file():
            raise VisualError(f"unknown project: {project_id!r}", status=404)
        return validate_project(self._read_json(path))

    def save_project(
        self, project_id: str, document: dict[str, Any], *, snapshot_name: str | None = None
    ) -> dict[str, Any]:
        """Autosave: validate, persist, and record a history snapshot."""
        validated = validate_project(document)
        if validated["id"] != sanitize_project_id(project_id):
            raise VisualError("project id in body does not match the URL id", status=400)
        self._write_json(self._project_path(project_id), validated)
        self._snapshot(validated, name=snapshot_name)
        return validated

    def delete_project(self, project_id: str) -> dict[str, Any]:
        path = self._project_path(project_id)
        if not path.is_file():
            raise VisualError(f"unknown project: {project_id!r}", status=404)
        path.unlink()
        history = self.history_dir / sanitize_project_id(project_id)
        if history.is_dir():
            shutil.rmtree(history)
        return {"ok": True, "id": sanitize_project_id(project_id)}

    # -- pages -----------------------------------------------------------------------
    def add_page(self, project_id: str, name: str, route: str | None = None) -> dict[str, Any]:
        document = self.get_project(project_id)
        page_name = str(name or "Page").strip() or "Page"
        page = blank_page(page_name, route or f"/{slugify(page_name, 'page')}")
        base_id, suffix = page["id"], 2
        existing = {p["id"] for p in document["pages"]}
        while page["id"] in existing:
            page["id"] = f"{base_id}-{suffix}"
            suffix += 1
        document["pages"].append(page)
        return self.save_project(project_id, document)

    def update_page(self, project_id: str, page_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        document = self.get_project(project_id)
        for page in document["pages"]:
            if page["id"] == page_id:
                if "name" in updates:
                    page["name"] = str(updates["name"])
                if "route" in updates:
                    page["route"] = str(updates["route"])
                if "root" in updates:
                    page["root"] = updates["root"]
                return self.save_project(project_id, document)
        raise VisualError(f"unknown page: {page_id!r}", status=404)

    def delete_page(self, project_id: str, page_id: str) -> dict[str, Any]:
        document = self.get_project(project_id)
        if len(document["pages"]) <= 1:
            raise VisualError("a project needs at least one page", status=409)
        remaining = [p for p in document["pages"] if p["id"] != page_id]
        if len(remaining) == len(document["pages"]):
            raise VisualError(f"unknown page: {page_id!r}", status=404)
        document["pages"] = remaining
        return self.save_project(project_id, document)

    def patch(self, project_id: str, page_id: str, op: dict[str, Any]) -> dict[str, Any]:
        document = apply_patch(self.get_project(project_id), page_id, op)
        return self.save_project(project_id, document)

    # -- history -----------------------------------------------------------------------
    def _snapshot(self, document: dict[str, Any], name: str | None = None) -> dict[str, Any]:
        snapshot = make_snapshot(document, name)
        directory = self.history_dir / document["id"]
        directory.mkdir(parents=True, exist_ok=True)
        # Microsecond versions can collide on fast successive saves.
        version = snapshot["version"]
        counter = 0
        while (directory / f"{version}.json").exists():
            counter += 1
            version = f"{snapshot['version'][:-2]}{counter:02d}"
        snapshot["version"] = version
        self._write_json(directory / f"{version}.json", snapshot)
        snapshots = sorted(directory.glob("*.json"))
        for stale in snapshots[: max(0, len(snapshots) - HISTORY_CAP)]:
            stale.unlink()
        return {
            "version": snapshot["version"],
            "name": snapshot["name"],
            "createdAt": snapshot["createdAt"],
        }

    def list_history(self, project_id: str) -> list[dict[str, Any]]:
        self.get_project(project_id)  # 404 for unknown projects
        directory = self.history_dir / sanitize_project_id(project_id)
        entries = []
        if directory.is_dir():
            for path in sorted(directory.glob("*.json"), reverse=True):
                try:
                    snapshot = self._read_json(path)
                except VisualError:
                    continue
                entries.append(
                    {
                        "version": snapshot.get("version", path.stem),
                        "name": snapshot.get("name", ""),
                        "createdAt": snapshot.get("createdAt", ""),
                    }
                )
        return entries

    def create_snapshot(self, project_id: str, name: str | None = None) -> dict[str, Any]:
        return self._snapshot(self.get_project(project_id), name=name)

    def restore_history(self, project_id: str, version: str) -> dict[str, Any]:
        if not _VERSION_RE.match(str(version)):
            raise VisualError(f"invalid history version: {version!r}")
        path = self.history_dir / sanitize_project_id(project_id) / f"{version}.json"
        if not path.is_file():
            raise VisualError(f"unknown history version: {version!r}", status=404)
        snapshot = self._read_json(path)
        return self.save_project(
            project_id, snapshot["project"], snapshot_name=f"restored {version}"
        )

    # -- shared components / themes ------------------------------------------------------
    def _shared_path(self, filename: str) -> Path:
        return self.base / filename

    def _read_shared(self, filename: str) -> list[dict[str, Any]]:
        path = self._shared_path(filename)
        if not path.is_file():
            return []
        data = self._read_json(path)
        return data if isinstance(data, list) else []

    def list_shared_components(self) -> list[dict[str, Any]]:
        return self._read_shared("components.json")

    def upsert_shared_component(self, definition: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(definition, dict) or not definition.get("id"):
            raise VisualError("component definition needs an id")
        # Validate the tree by embedding it in a throwaway project.
        probe = new_project("probe")
        probe["components"] = [definition]
        validated = validate_project(probe)["components"][0]
        components = [c for c in self.list_shared_components() if c.get("id") != validated["id"]]
        components.append(validated)
        self._write_json(self._shared_path("components.json"), components)
        return validated

    def delete_shared_component(self, component_id: str) -> dict[str, Any]:
        components = self.list_shared_components()
        remaining = [c for c in components if c.get("id") != component_id]
        if len(remaining) == len(components):
            raise VisualError(f"unknown shared component: {component_id!r}", status=404)
        self._write_json(self._shared_path("components.json"), remaining)
        return {"ok": True, "id": component_id}

    def list_shared_themes(self) -> list[dict[str, Any]]:
        return self._read_shared("themes.json")

    def upsert_shared_theme(self, theme: dict[str, Any]) -> dict[str, Any]:
        validated = validate_theme(theme)
        themes = [t for t in self.list_shared_themes() if t.get("name") != validated["name"]]
        themes.append(validated)
        self._write_json(self._shared_path("themes.json"), themes)
        return validated

    def delete_shared_theme(self, name: str) -> dict[str, Any]:
        themes = self.list_shared_themes()
        remaining = [t for t in themes if t.get("name") != name]
        if len(remaining) == len(themes):
            raise VisualError(f"unknown shared theme: {name!r}", status=404)
        self._write_json(self._shared_path("themes.json"), remaining)
        return {"ok": True, "name": name}

    def apply_theme(self, project_id: str, theme: Any) -> dict[str, Any]:
        """Apply a preset name or a full theme object to a project."""
        if isinstance(theme, str):
            resolved = get_preset_theme(theme)
            if resolved is None:
                shared = [t for t in self.list_shared_themes() if t.get("name") == theme]
                if not shared:
                    raise VisualError(f"unknown theme: {theme!r}", status=404)
                resolved = shared[0]
        else:
            resolved = validate_theme(theme)
        document = self.get_project(project_id)
        document["theme"] = resolved
        return self.save_project(project_id, document)

    # -- assets ----------------------------------------------------------------------------
    def upload_asset(self, filename: str, content: bytes) -> dict[str, Any]:
        name = Path(str(filename or "")).name
        suffix = Path(name).suffix.lower()
        if suffix not in _ASSET_TYPES:
            raise VisualError(
                f"unsupported asset type {suffix or name!r} "
                f"(allowed: {', '.join(sorted(_ASSET_TYPES))})"
            )
        if len(content) > MAX_ASSET_BYTES:
            raise VisualError(f"asset too large (max {MAX_ASSET_BYTES} bytes)", status=413)
        magic, _mime = _ASSET_TYPES[suffix]
        if suffix == ".svg":
            head = content[:512].lstrip().lower()
            if b"<svg" not in head and not head.startswith(b"<?xml"):
                raise VisualError("asset content does not look like an SVG image")
            if b"<script" in content.lower():
                raise VisualError("SVG assets must not contain <script>")
        elif suffix == ".webp":
            if content[:4] != b"RIFF" or content[8:12] != b"WEBP":
                raise VisualError("asset content does not match its extension")
        elif not content.startswith(magic):
            raise VisualError("asset content does not match its extension")
        stem = slugify(Path(name).stem, "asset")
        safe_name = f"{stem}{suffix}"
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        target = self.assets_dir / safe_name
        counter = 2
        while target.exists() and target.read_bytes() != content:
            safe_name = f"{stem}-{counter}{suffix}"
            target = self.assets_dir / safe_name
            counter += 1
        target.write_bytes(content)
        return {"name": safe_name, "size": len(content), "url": f"/api/visual/assets/{safe_name}"}

    def list_assets(self) -> list[dict[str, Any]]:
        assets = []
        if self.assets_dir.is_dir():
            for path in sorted(self.assets_dir.iterdir()):
                if path.is_file():
                    assets.append(
                        {
                            "name": path.name,
                            "size": path.stat().st_size,
                            "url": f"/api/visual/assets/{path.name}",
                        }
                    )
        return assets

    def asset_path(self, name: str) -> Path:
        """Safe serving path for an asset name (no traversal)."""
        safe = Path(str(name or "")).name
        if safe != name or Path(safe).suffix.lower() not in _ASSET_TYPES:
            raise VisualError(f"unknown asset: {name!r}", status=404)
        path = self._confined(self.assets_dir / safe)
        if not path.is_file():
            raise VisualError(f"unknown asset: {name!r}", status=404)
        return path

    @staticmethod
    def asset_media_type(name: str) -> str:
        return _ASSET_TYPES.get(Path(name).suffix.lower(), (b"", "application/octet-stream"))[1]

    # -- export / import ---------------------------------------------------------------------
    def export_zip(self, project_id: str) -> bytes:
        document = self.get_project(project_id)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "project.json", json.dumps(document, indent=2, ensure_ascii=False) + "\n"
            )
            for asset in self.list_assets():
                archive.write(self.assets_dir / asset["name"], f"assets/{asset['name']}")
        return buffer.getvalue()

    def import_project(self, document: dict[str, Any]) -> dict[str, Any]:
        validated = validate_project(document)
        if self._project_path(validated["id"]).exists():
            base, suffix = validated["id"], 2
            while self._project_path(f"{base}-{suffix}").exists():
                suffix += 1
            validated["id"] = f"{base}-{suffix}"
        self._write_json(self._project_path(validated["id"]), validated)
        self._snapshot(validated, name="imported")
        return validated

    def import_zip(self, content: bytes) -> dict[str, Any]:
        if len(content) > MAX_IMPORT_BYTES:
            raise VisualError("import archive too large", status=413)
        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as exc:
            raise VisualError(f"invalid zip archive: {exc}") from exc
        document: dict[str, Any] | None = None
        total = 0
        for info in archive.infolist():
            name = info.filename
            if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                raise VisualError(f"unsafe path in archive: {name!r}")
            total += info.file_size
            if total > MAX_IMPORT_BYTES:
                raise VisualError("import archive too large", status=413)
            if name == "project.json":
                try:
                    document = json.loads(archive.read(info))
                except ValueError as exc:
                    raise VisualError(f"invalid project.json in archive: {exc}") from exc
            elif name.startswith("assets/") and not info.is_dir():
                self.upload_asset(Path(name).name, archive.read(info))
        if document is None:
            raise VisualError("archive contains no project.json")
        return self.import_project(document)

    # -- code generation ------------------------------------------------------------------------
    def generate_project(
        self,
        project_id: str,
        target: str = "html",
        styling: str = "css",
        output_dir: str | None = None,
        force: bool = False,
        component_per_file: bool = False,
    ) -> dict[str, Any]:
        document = self.get_project(project_id)
        # Shared custom components are available to code generation.
        known = {c["id"] for c in document["components"]}
        for definition in self.list_shared_components():
            if definition.get("id") not in known:
                document["components"].append(definition)
        result = generate(document, target, styling, component_per_file=component_per_file)
        if output_dir:
            destination = self._confined(self.root / output_dir)
        else:
            destination = self.base / "generated" / document["id"] / target
        write_report = write_generated(result["files"], destination, force=force)
        # Copy uploaded assets next to html output so <img> paths work.
        if target == "html" and self.assets_dir.is_dir():
            assets_out = destination / "assets"
            for asset in self.list_assets():
                assets_out.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.assets_dir / asset["name"], assets_out / asset["name"])
        report = {**result["report"], **write_report}
        report["outputDir"] = (
            str(destination.relative_to(self.root))
            if destination.is_relative_to(self.root)
            else str(destination)
        )
        return report
