# Visual document model (Milestone 8): schemaVersion 1.
#
# A project document is plain JSON::
#
#     {schemaVersion: 1, id, name,
#      theme: {name, tokens: {colors, typography, spacing, radius,
#              shadows}, dark: {colors}},
#      pages: [{id, name, route, root: Node}],
#      components: [{id, name, propsSchema, slots, root: Node}],
#      assets: []}
#
# A Node is ``{id, type, name?, props, styles, responsive:
# {tablet, mobile}, children, bindings, events, hidden?, locked?}``.
# ``bindings`` maps a prop name to ``{endpoint, jsonPath}`` (plus the
# special ``repeat`` binding for lists); ``events`` maps an event name
# to ``{endpoint, method}`` (form ``submit`` is the supported event).
# Custom-component instances use type ``"custom:<id>"`` (see
# components.py).
#
# Validation raises VisualError with a JSON path (``pages[0].root.
# children[2].props``) so the builder can point at the problem.
# Patch operations are pure functions: they return a new document and
# never mutate the input, which is what makes undo/redo trivial.
from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime
from typing import Any

from spanstack_visual.components import COMPONENTS, get_block, is_custom_type, make_node, new_id
from spanstack_visual.errors import VisualError
from spanstack_visual.sanitize import slugify
from spanstack_visual.themes import empty_theme

SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_ROUTE_RE = re.compile(r"^/[A-Za-z0-9/_-]*$")


def sanitize_project_id(value: object) -> str:
    """Validate/normalize a project id (used as a file name)."""
    candidate = slugify(str(value or ""), fallback="")
    if not _ID_RE.match(candidate):
        raise VisualError(f"invalid project id: {value!r}")
    return candidate


def _fail(path: str, message: str) -> VisualError:
    return VisualError(f"{path}: {message}" if path else message)


def _require_dict(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(path, "must be an object")
    return value


def _require_str(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(path, "must be a non-empty string")
    return value


def validate_node(node: Any, path: str, seen_ids: set[str]) -> dict[str, Any]:
    """Validate + normalize one node tree (defaults filled in)."""
    node = _require_dict(node, path)
    node_id = _require_str(node.get("id"), f"{path}.id")
    if not _NODE_ID_RE.match(node_id):
        raise _fail(f"{path}.id", f"invalid node id {node_id!r}")
    if node_id in seen_ids:
        raise _fail(f"{path}.id", f"duplicate node id {node_id!r} in page")
    seen_ids.add(node_id)
    type_ = _require_str(node.get("type"), f"{path}.type")
    if type_ not in COMPONENTS and type_ != "page" and not is_custom_type(type_):
        raise _fail(f"{path}.type", f"unknown component type {type_!r}")
    for key in ("props", "styles", "bindings", "events"):
        if key in node and not isinstance(node[key], dict):
            raise _fail(f"{path}.{key}", "must be an object")
    responsive = node.get("responsive") or {}
    if not isinstance(responsive, dict):
        raise _fail(f"{path}.responsive", "must be an object")
    for breakpoint in ("tablet", "mobile"):
        if breakpoint in responsive and not isinstance(responsive[breakpoint], dict):
            raise _fail(f"{path}.responsive.{breakpoint}", "must be an object")
    children = node.get("children") or []
    if not isinstance(children, list):
        raise _fail(f"{path}.children", "must be a list")
    normalized: dict[str, Any] = {
        "id": node_id,
        "type": type_,
        "props": copy.deepcopy(node.get("props") or {}),
        "styles": copy.deepcopy(node.get("styles") or {}),
        "responsive": {
            "tablet": copy.deepcopy(responsive.get("tablet") or {}),
            "mobile": copy.deepcopy(responsive.get("mobile") or {}),
        },
        "children": [
            validate_node(child, f"{path}.children[{index}]", seen_ids)
            for index, child in enumerate(children)
        ],
        "bindings": copy.deepcopy(node.get("bindings") or {}),
        "events": copy.deepcopy(node.get("events") or {}),
    }
    if node.get("name"):
        normalized["name"] = str(node["name"])
    if node.get("hidden"):
        normalized["hidden"] = True
    if node.get("locked"):
        normalized["locked"] = True
    return normalized


def validate_theme(theme: Any, path: str = "theme") -> dict[str, Any]:
    if theme is None:
        return empty_theme()
    theme = _require_dict(theme, path)
    tokens = theme.get("tokens") or {}
    if not isinstance(tokens, dict):
        raise _fail(f"{path}.tokens", "must be an object")
    normalized_tokens: dict[str, Any] = {}
    for group in ("colors", "typography", "spacing", "radius", "shadows"):
        values = tokens.get(group) or {}
        if not isinstance(values, dict):
            raise _fail(f"{path}.tokens.{group}", "must be an object")
        normalized_tokens[group] = {str(k): str(v) for k, v in values.items()}
    dark = theme.get("dark")
    if isinstance(dark, bool):  # Studio UI sends a boolean dark-mode flag
        dark = {"colors": {}, "enabled": dark}
    dark = dark or {}
    if not isinstance(dark, dict):
        raise _fail(f"{path}.dark", "must be an object or boolean")
    dark_colors = dark.get("colors") or {}
    if not isinstance(dark_colors, dict):
        raise _fail(f"{path}.dark.colors", "must be an object")
    normalized_dark: dict[str, Any] = {"colors": {str(k): str(v) for k, v in dark_colors.items()}}
    if isinstance(dark.get("enabled"), bool):
        normalized_dark["enabled"] = dark["enabled"]
    return {
        "name": str(theme.get("name") or "spanstack-dark"),
        "tokens": normalized_tokens,
        "dark": normalized_dark,
    }


def _props_schema(definition: dict[str, Any]) -> dict[str, Any]:
    """Accept propsSchema dict or the Studio UI's props list [{name,kind,default}]."""
    schema = definition.get("propsSchema")
    if isinstance(schema, dict) and schema:
        return copy.deepcopy(schema)
    props = definition.get("props")
    if isinstance(props, list):
        return {
            str(prop["name"]): {
                "kind": str(prop.get("kind") or "text"),
                "default": copy.deepcopy(prop.get("default", "")),
            }
            for prop in props
            if isinstance(prop, dict) and prop.get("name")
        }
    return copy.deepcopy(schema or {})


def validate_project(data: Any) -> dict[str, Any]:
    """Validate + normalize a project document (schemaVersion 1)."""
    data = migrate_project(data)
    project_id = sanitize_project_id(_require_str(data.get("id"), "id"))
    name = _require_str(data.get("name"), "name")
    pages = data.get("pages")
    if not isinstance(pages, list) or not pages:
        raise _fail("pages", "must be a non-empty list")
    normalized_pages = []
    seen_pages: set[str] = set()
    seen_routes: set[str] = set()
    for index, page in enumerate(pages):
        path = f"pages[{index}]"
        page = _require_dict(page, path)
        page_id = _require_str(page.get("id"), f"{path}.id")
        if page_id in seen_pages:
            raise _fail(f"{path}.id", f"duplicate page id {page_id!r}")
        seen_pages.add(page_id)
        route = str(page.get("route") or "/")
        if not _ROUTE_RE.match(route):
            raise _fail(f"{path}.route", f"invalid route {route!r} (must start with /)")
        if route in seen_routes:
            raise _fail(f"{path}.route", f"duplicate route {route!r}")
        seen_routes.add(route)
        if "root" not in page:
            raise _fail(f"{path}.root", "is required")
        normalized_pages.append(
            {
                "id": page_id,
                "name": str(page.get("name") or page_id),
                "route": route,
                "root": validate_node(page["root"], f"{path}.root", set()),
            }
        )
    components = data.get("components") or []
    if not isinstance(components, list):
        raise _fail("components", "must be a list")
    normalized_components = []
    for index, definition in enumerate(components):
        path = f"components[{index}]"
        definition = _require_dict(definition, path)
        normalized_components.append(
            {
                "id": _require_str(definition.get("id"), f"{path}.id"),
                "name": str(definition.get("name") or definition.get("id")),
                "propsSchema": _props_schema(definition),
                "slots": copy.deepcopy(definition.get("slots") or ["default"]),
                "root": validate_node(definition.get("root"), f"{path}.root", set()),
            }
        )
    assets = data.get("assets") or []
    if not isinstance(assets, list):
        raise _fail("assets", "must be a list")
    return {
        "schemaVersion": SCHEMA_VERSION,
        "id": project_id,
        "name": name,
        "theme": validate_theme(data.get("theme")),
        "pages": normalized_pages,
        "components": normalized_components,
        "assets": copy.deepcopy(assets),
    }


def migrate_project(data: Any) -> dict[str, Any]:
    """Migrate older documents to schemaVersion 1.

    v0 documents had no ``schemaVersion``, a single ``page`` object
    instead of ``pages``, and nodes without responsive/bindings/events.
    Anything newer than v1 is rejected rather than silently mangled.
    """
    data = _require_dict(data, "")
    version = data.get("schemaVersion", 0)
    if not isinstance(version, int):
        raise _fail("schemaVersion", "must be an integer")
    if version > SCHEMA_VERSION:
        raise _fail(
            "schemaVersion",
            f"unsupported schemaVersion {version} (this build supports {SCHEMA_VERSION})",
        )
    if version == SCHEMA_VERSION:
        return copy.deepcopy(data)
    migrated = copy.deepcopy(data)
    migrated["schemaVersion"] = SCHEMA_VERSION
    if "pages" not in migrated and isinstance(migrated.get("page"), dict):
        page = migrated.pop("page")
        migrated["pages"] = [
            {
                "id": page.get("id") or "home",
                "name": page.get("name") or "Home",
                "route": page.get("route") or "/",
                "root": page.get("root"),
            }
        ]
    migrated.setdefault("components", [])
    migrated.setdefault("assets", [])
    migrated.setdefault("theme", empty_theme())
    return migrated


def export_json(project: dict[str, Any]) -> str:
    return json.dumps(validate_project(project), indent=2, ensure_ascii=False) + "\n"


def import_json(text: str | bytes) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError) as exc:
        raise VisualError(f"invalid project JSON: {exc}") from exc
    return validate_project(data)


# -- factories -------------------------------------------------------------------


def blank_page(name: str = "Home", route: str = "/") -> dict[str, Any]:
    return {
        "id": slugify(name, "home"),
        "name": name,
        "route": route,
        "root": make_node(
            "section",
            children=[
                make_node(
                    "container",
                    children=[
                        make_node("heading", {"text": name, "level": 1}),
                        make_node("text", {"text": "Start building with the visual editor."}),
                    ],
                ),
            ],
        ),
    }


def new_project(
    name: str, template: str = "blank", project_id: str | None = None
) -> dict[str, Any]:
    """Create a project document from the blank/landing template."""
    if template not in ("blank", "landing"):
        raise VisualError(f"unknown template {template!r} (blank|landing)")
    resolved_id = sanitize_project_id(project_id or slugify(name, "project"))
    if template == "landing":
        root = make_node(
            "section",
            children=[
                get_block("hero"),
                get_block("features"),
                get_block("pricing"),
            ],
            styles={"padding": "0"},
        )
        pages = [{"id": "home", "name": "Home", "route": "/", "root": root}]
    else:
        pages = [blank_page()]
    return validate_project(
        {
            "schemaVersion": SCHEMA_VERSION,
            "id": resolved_id,
            "name": name,
            "theme": empty_theme(),
            "pages": pages,
            "components": [],
            "assets": [],
        }
    )


# -- node tree helpers -------------------------------------------------------------


def find_node(root: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    if root.get("id") == node_id:
        return root
    for child in root.get("children") or []:
        found = find_node(child, node_id)
        if found is not None:
            return found
    return None


def _find_parent(root: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    for child in root.get("children") or []:
        if child.get("id") == node_id:
            return root
        found = _find_parent(child, node_id)
        if found is not None:
            return found
    return None


def _fresh_ids(node: dict[str, Any]) -> dict[str, Any]:
    clone = copy.deepcopy(node)
    clone["id"] = new_id()
    clone["children"] = [_fresh_ids(child) for child in clone.get("children") or []]
    return clone


def _page(project: dict[str, Any], page_id: str) -> dict[str, Any]:
    for page in project["pages"]:
        if page["id"] == page_id:
            return page
    raise VisualError(f"unknown page: {page_id!r}", status=404)


def apply_patch(project: dict[str, Any], page_id: str, op: dict[str, Any]) -> dict[str, Any]:
    """Apply one node patch op; returns a new validated document.

    Ops: ``add {parentId, node, index?}``, ``move {nodeId,
    newParentId, index?}``, ``update {nodeId, patch}`` (patch may set
    name/props/styles/responsive/bindings/events/hidden/locked; dict
    fields merge shallowly), ``delete {nodeId}``, ``duplicate
    {nodeId}``.  Locked nodes refuse update/move/delete; the page root
    refuses move/delete.
    """
    if not isinstance(op, dict):
        raise VisualError("patch op must be an object")
    kind = str(op.get("kind") or "")
    result = validate_project(project)
    page = _page(result, page_id)
    root = page["root"]

    def require_node(node_id: Any) -> dict[str, Any]:
        node = find_node(root, str(node_id or ""))
        if node is None:
            raise VisualError(f"unknown node: {node_id!r}", status=404)
        return node

    def require_unlocked(node: dict[str, Any]) -> None:
        if node.get("locked"):
            raise VisualError(f"node {node['id']!r} is locked", status=409)

    if kind == "add":
        parent = require_node(op.get("parentId"))
        require_unlocked(parent)
        child = validate_node(op.get("node"), "op.node", set())
        if find_node(root, child["id"]) is not None:
            child = _fresh_ids(child)
        index = op.get("index")
        if isinstance(index, int) and 0 <= index <= len(parent["children"]):
            parent["children"].insert(index, child)
        else:
            parent["children"].append(child)
    elif kind == "move":
        node = require_node(op.get("nodeId"))
        require_unlocked(node)
        if node is root:
            raise VisualError("the page root cannot be moved", status=409)
        new_parent = require_node(op.get("newParentId"))
        require_unlocked(new_parent)
        if find_node(node, new_parent["id"]) is not None:
            raise VisualError("cannot move a node into itself or its descendant", status=409)
        old_parent = _find_parent(root, node["id"])
        assert old_parent is not None
        old_parent["children"] = [c for c in old_parent["children"] if c["id"] != node["id"]]
        index = op.get("index")
        if isinstance(index, int) and 0 <= index <= len(new_parent["children"]):
            new_parent["children"].insert(index, node)
        else:
            new_parent["children"].append(node)
    elif kind == "update":
        node = require_node(op.get("nodeId"))
        patch = op.get("patch")
        if not isinstance(patch, dict) or not patch:
            raise VisualError("update op needs a non-empty patch object")
        if node.get("locked") and set(patch) != {"locked"}:
            raise VisualError(f"node {node['id']!r} is locked", status=409)
        for key in ("props", "styles", "bindings", "events"):
            if key in patch:
                if not isinstance(patch[key], dict):
                    raise VisualError(f"patch.{key} must be an object")
                node[key] = {**node.get(key, {}), **copy.deepcopy(patch[key])}
        if "responsive" in patch:
            if not isinstance(patch["responsive"], dict):
                raise VisualError("patch.responsive must be an object")
            for breakpoint in ("tablet", "mobile"):
                if breakpoint in patch["responsive"]:
                    node["responsive"][breakpoint] = {
                        **node["responsive"].get(breakpoint, {}),
                        **copy.deepcopy(patch["responsive"][breakpoint]),
                    }
        if "name" in patch:
            if patch["name"]:
                node["name"] = str(patch["name"])
            else:
                node.pop("name", None)
        for key in ("hidden", "locked"):
            if key in patch:
                if patch[key]:
                    node[key] = True
                else:
                    node.pop(key, None)
    elif kind == "delete":
        node = require_node(op.get("nodeId"))
        require_unlocked(node)
        if node is root:
            raise VisualError("the page root cannot be deleted", status=409)
        parent_node = _find_parent(root, node["id"])
        assert parent_node is not None
        parent_node["children"] = [c for c in parent_node["children"] if c["id"] != node["id"]]
    elif kind == "duplicate":
        node = require_node(op.get("nodeId"))
        clone = _fresh_ids(node)
        if node is root:
            root["children"].append(clone)
        else:
            parent_node = _find_parent(root, node["id"])
            assert parent_node is not None
            index = parent_node["children"].index(node)
            parent_node["children"].insert(index + 1, clone)
    else:
        raise VisualError(f"unknown patch op kind {kind!r} (add|move|update|delete|duplicate)")
    return validate_project(result)


# -- history / snapshots -----------------------------------------------------------


class DocumentHistory:
    """Undo/redo stack over immutable project documents."""

    def __init__(self, initial: dict[str, Any], cap: int = 100) -> None:
        self._cap = max(2, cap)
        self._past: list[dict[str, Any]] = []
        self._current = validate_project(initial)
        self._future: list[dict[str, Any]] = []

    @property
    def current(self) -> dict[str, Any]:
        return copy.deepcopy(self._current)

    @property
    def can_undo(self) -> bool:
        return bool(self._past)

    @property
    def can_redo(self) -> bool:
        return bool(self._future)

    def push(self, document: dict[str, Any]) -> dict[str, Any]:
        self._past.append(self._current)
        del self._past[: max(0, len(self._past) - (self._cap - 1))]
        self._current = validate_project(document)
        self._future = []
        return self.current

    def undo(self) -> dict[str, Any]:
        if not self._past:
            raise VisualError("nothing to undo", status=409)
        self._future.append(self._current)
        self._current = self._past.pop()
        return self.current

    def redo(self) -> dict[str, Any]:
        if not self._future:
            raise VisualError("nothing to redo", status=409)
        self._past.append(self._current)
        self._current = self._future.pop()
        return self.current


def make_snapshot(project: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    """A version snapshot record wrapping a validated document."""
    now = datetime.now(UTC)
    return {
        "version": now.strftime("%Y%m%dT%H%M%S%f"),
        "name": name or "",
        "createdAt": now.isoformat(),
        "project": validate_project(project),
    }
