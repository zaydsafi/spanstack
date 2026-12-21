# Workspace service: confined file access, tree, CRUD, search/replace,
# settings and recent-workspaces persistence for Spanstack Studio.
#
# Confinement rule: every client-supplied path is resolved (symlinks
# included) and must land inside the workspace root; ``..`` escapes,
# absolute paths outside the root and symlink escapes are rejected with
# a 400 StudioError.  API paths are workspace-relative POSIX paths; the
# root itself is "".
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from spanstack_studio.errors import StudioError

IGNORED_DIRS = frozenset(
    {".git", "node_modules", ".venv", "target", "__pycache__", "dist", ".spanstack"}
)
MAX_TREE_DEPTH = 10
MAX_TREE_ENTRIES = 5000
MAX_SEARCH_MATCHES = 1000
MAX_SEARCH_FILE_SIZE = 1024 * 1024
MAX_READ_SIZE = 10 * 1024 * 1024


def default_config_dir() -> Path:
    """User config dir: ``$XDG_CONFIG_HOME`` or ``~/.config``."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) if xdg else Path.home() / ".config"


def _recent_file(config_dir: Path | str | None) -> Path:
    base = Path(config_dir) if config_dir is not None else default_config_dir()
    return base / "spanstack" / "studio.json"


def load_recent_workspaces(config_dir: Path | str | None = None) -> list[str]:
    try:
        data = json.loads(_recent_file(config_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    recent = data.get("recent_workspaces") if isinstance(data, dict) else None
    return [str(item) for item in recent] if isinstance(recent, list) else []


def record_recent_workspace(
    workspace: Path | str, config_dir: Path | str | None = None, limit: int = 10
) -> list[str]:
    """Prepend ``workspace`` to the recent list in the user config file."""
    resolved = str(Path(workspace).expanduser().resolve())
    recent = [item for item in load_recent_workspaces(config_dir) if item != resolved]
    recent.insert(0, resolved)
    recent = recent[:limit]
    target = _recent_file(config_dir)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"recent_workspaces": recent}, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass  # recents are a convenience; never fail app startup over them
    return recent


def is_binary_bytes(data: bytes) -> bool:
    return b"\x00" in data[:8192]


class Workspace:
    """One confined workspace directory."""

    def __init__(self, root: Path | str) -> None:
        resolved = Path(root).expanduser().resolve()
        if not resolved.is_dir():
            raise StudioError(f"workspace is not a directory: {root}", status=400)
        self.root = resolved
        self._lock = threading.Lock()
        # Undo stack for search/replace: [{relative_path: original_text}]
        self._undo_stack: list[dict[str, str]] = []

    # -- confinement -------------------------------------------------------
    def resolve(self, path: str | Path | None) -> Path:
        """Resolve a client path inside the workspace or raise 400."""
        raw = "" if path is None else str(path)
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise StudioError(f"path escapes the workspace: {raw!r}", status=400)
        return resolved

    def relative(self, path: Path) -> str:
        """Workspace-relative POSIX path ("" for the root)."""
        if path == self.root:
            return ""
        return path.relative_to(self.root).as_posix()

    def _require_not_root(self, resolved: Path, action: str) -> None:
        if resolved == self.root:
            raise StudioError(f"cannot {action} the workspace root", status=400)

    # -- tree / read ---------------------------------------------------------
    def tree(self, path: str | None = None) -> dict[str, Any]:
        start = self.resolve(path or "")
        if not start.is_dir():
            raise StudioError(f"not a directory: {path!r}", status=400)
        counter = [0]

        def build(directory: Path, depth: int) -> list[dict[str, Any]]:
            entries: list[dict[str, Any]] = []
            try:
                children = sorted(
                    directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
                )
            except OSError:
                return entries
            for child in children:
                if counter[0] >= MAX_TREE_ENTRIES:
                    break
                if child.is_dir() and child.name in IGNORED_DIRS:
                    continue
                # Never follow a symlink out of the workspace.
                try:
                    resolved = child.resolve()
                except OSError:
                    continue
                if resolved != self.root and self.root not in resolved.parents:
                    continue
                counter[0] += 1
                entry: dict[str, Any] = {
                    "name": child.name,
                    "path": self.relative(child),
                    "type": "dir" if child.is_dir() else "file",
                }
                if child.is_dir() and depth < MAX_TREE_DEPTH:
                    entry["children"] = build(child, depth + 1)
                entries.append(entry)
            return entries

        return {"path": self.relative(start), "entries": build(start, 0)}

    def read(self, path: str) -> dict[str, Any]:
        from spanstack_studio.editor import detect_language

        target = self.resolve(path)
        if not target.is_file():
            raise StudioError(f"no such file: {path!r}", status=404)
        size = target.stat().st_size
        if size > MAX_READ_SIZE:
            raise StudioError(f"file too large to read: {path!r} ({size} bytes)", status=413)
        data = target.read_bytes()
        binary = is_binary_bytes(data)
        content: str | None = None
        if not binary:
            try:
                content = data.decode("utf-8")
            except UnicodeDecodeError:
                binary = True
        return {
            "path": self.relative(target),
            "content": content,
            "language": detect_language(target.name),
            "binary": binary,
            "size": size,
        }

    def read_text(self, path: str) -> str:
        result = self.read(path)
        if result["binary"] or result["content"] is None:
            raise StudioError(f"file is binary: {path!r}", status=400)
        return str(result["content"])

    # -- mutations -----------------------------------------------------------
    def write(self, path: str, content: str) -> dict[str, Any]:
        target = self.resolve(path)
        self._require_not_root(target, "write")
        if target.is_dir():
            raise StudioError(f"path is a directory: {path!r}", status=400)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "path": self.relative(target)}

    def create(self, path: str, content: str = "", directory: bool = False) -> dict[str, Any]:
        target = self.resolve(path)
        self._require_not_root(target, "create")
        if target.exists() or target.is_symlink():
            raise StudioError(f"already exists: {path!r}", status=409)
        if directory:
            target.mkdir(parents=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return {"ok": True, "path": self.relative(target)}

    def rename(self, source: str, destination: str) -> dict[str, Any]:
        src = self.resolve(source)
        dst = self.resolve(destination)
        self._require_not_root(src, "rename")
        self._require_not_root(dst, "rename to")
        if not src.exists():
            raise StudioError(f"no such path: {source!r}", status=404)
        if dst.exists() or dst.is_symlink():
            raise StudioError(f"already exists: {destination!r}", status=409)
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return {"ok": True, "from": self.relative(src), "to": self.relative(dst)}

    def delete(self, path: str) -> dict[str, Any]:
        target = self.resolve(path)
        self._require_not_root(target, "delete")
        if not target.exists() and not target.is_symlink():
            raise StudioError(f"no such path: {path!r}", status=404)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"ok": True, "path": self.relative(target)}

    # -- settings --------------------------------------------------------------
    @property
    def _settings_file(self) -> Path:
        return self.root / ".spanstack" / "studio.json"

    def get_settings(self) -> dict[str, Any]:
        try:
            data = json.loads(self._settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def put_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Merge ``settings`` (shallow) into ``.spanstack/studio.json``."""
        if not isinstance(settings, dict):
            raise StudioError("settings must be an object", status=400)
        merged = {**self.get_settings(), **settings}
        self._settings_file.parent.mkdir(parents=True, exist_ok=True)
        self._settings_file.write_text(
            json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return merged

    # -- search / replace --------------------------------------------------------
    def iter_text_files(self) -> list[Path]:
        """All non-ignored, non-binary, size-capped files (sorted)."""
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
            for name in sorted(filenames):
                candidate = Path(dirpath) / name
                try:
                    resolved = candidate.resolve()
                    if self.root not in resolved.parents:
                        continue
                    if candidate.stat().st_size > MAX_SEARCH_FILE_SIZE:
                        continue
                    data = candidate.read_bytes()
                except OSError:
                    continue
                if is_binary_bytes(data):
                    continue
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                files.append(candidate)
        return files

    @staticmethod
    def _compile_pattern(
        query: str, regex: bool, case_sensitive: bool, whole_word: bool
    ) -> re.Pattern[str]:
        if not query:
            raise StudioError("search query must not be empty", status=400)
        pattern = query if regex else re.escape(query)
        if whole_word:
            pattern = rf"\b(?:{pattern})\b"
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            return re.compile(pattern, flags)
        except re.error as exc:
            raise StudioError(f"invalid search pattern: {exc}", status=400) from exc

    def search(
        self,
        query: str,
        regex: bool = False,
        case_sensitive: bool = False,
        whole_word: bool = False,
    ) -> dict[str, Any]:
        pattern = self._compile_pattern(query, regex, case_sensitive, whole_word)
        matches: list[dict[str, Any]] = []
        truncated = False
        for file_path in self.iter_text_files():
            try:
                text = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                for match in pattern.finditer(line):
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        truncated = True
                        break
                    matches.append(
                        {
                            "path": self.relative(file_path),
                            "line": line_no,
                            "column": match.start() + 1,
                            "text": line.strip()[:300],
                        }
                    )
                if truncated:
                    break
            if truncated:
                break
        return {"matches": matches, "truncated": truncated}

    def replace(
        self,
        query: str,
        replacement: str,
        regex: bool = False,
        case_sensitive: bool = False,
        whole_word: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        pattern = self._compile_pattern(query, regex, case_sensitive, whole_word)
        preview: list[dict[str, Any]] = []
        originals: dict[str, str] = {}
        files_changed = 0
        replacements = 0
        for file_path in self.iter_text_files():
            try:
                text = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if regex:
                new_text, count = pattern.subn(replacement, text)
            else:
                new_text, count = pattern.subn(lambda _m: replacement, text)
            if count == 0:
                continue
            files_changed += 1
            replacements += count
            relative = self.relative(file_path)
            for line_no, line in enumerate(text.splitlines(), start=1):
                for match in pattern.finditer(line):
                    if len(preview) < MAX_SEARCH_MATCHES:
                        preview.append(
                            {
                                "path": relative,
                                "line": line_no,
                                "column": match.start() + 1,
                                "text": line.strip()[:300],
                            }
                        )
            if not dry_run:
                originals[relative] = text
                file_path.write_text(new_text, encoding="utf-8")
        if not dry_run and originals:
            with self._lock:
                self._undo_stack.append(originals)
        result: dict[str, Any] = {
            "files_changed": files_changed,
            "replacements": replacements,
        }
        if dry_run:
            result["preview"] = preview
        return result

    def undo_replace(self) -> dict[str, Any]:
        """Restore files changed by the most recent applied replace."""
        with self._lock:
            if not self._undo_stack:
                return {"ok": False}
            originals = self._undo_stack.pop()
        for relative, text in originals.items():
            target = self.resolve(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return {"ok": True, "files_restored": len(originals)}
