# File-backed registry storage.
#
# Layout::
#
#     <root>/index.json                  packages, reviews, api-key hashes
#     <root>/artifacts/<name>/<version>.zip
#
# Published versions are immutable: republishing the same name+version
# is rejected even with identical bytes.  Yanked versions disappear from
# search/resolution and refuse downloads (unless explicitly allowed),
# but stay in the index so lockfiles can explain what happened.
# The index is written atomically (temp file + rename).
from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from spanstack_registry import signing
from spanstack_registry.version import Version, validate_range

__all__ = ["CATEGORIES", "RegistryError", "RegistryStore", "render_readme"]

CATEGORIES = (
    "utilities",
    "visual",
    "data",
    "ai",
    "auth",
    "commerce",
    "security",
    "integrations",
    "themes",
    "other",
)

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_MAX_DOWNLOAD_EVENTS = 1000


class RegistryError(RuntimeError):
    """Registry failure with an HTTP-ish status for the server layer."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def render_readme(markdown: str) -> str:
    """Render a README to safe HTML: everything is escaped first, then a
    tiny markdown subset (headings, bold, inline code, lists, paragraphs)
    is applied to the escaped text, so raw HTML/scripts can never pass."""
    escaped = html.escape(markdown or "")
    lines: list[str] = []
    in_list = False
    for raw in escaped.splitlines():
        line = raw.strip()
        if line.startswith("- "):
            if not in_list:
                lines.append("<ul>")
                in_list = True
            lines.append(f"<li>{_inline(line[2:])}</li>")
            continue
        if in_list:
            lines.append("</ul>")
            in_list = False
        if not line:
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1)) + 1  # h1 in README -> h2 on page
            lines.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        else:
            lines.append(f"<p>{_inline(line)}</p>")
    if in_list:
        lines.append("</ul>")
    return "\n".join(lines)


def _inline(text: str) -> str:
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", text)


class RegistryStore:
    """One registry directory; safe for concurrent use within a process."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.artifacts_dir = self.root / "artifacts"
        self.index_file = self.root / "index.json"
        self._lock = threading.Lock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    # -- index io -------------------------------------------------------------
    def _read(self) -> dict[str, Any]:
        if self.index_file.is_file():
            try:
                data = json.loads(self.index_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("packages", {})
                    data.setdefault("api_keys", {})
                    return data
            except ValueError:
                pass
        return {"packages": {}, "api_keys": {}}

    def _write(self, index: dict[str, Any]) -> None:
        fd, tmp_name = tempfile.mkstemp(dir=self.root, prefix="index", suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8") as handle:
                json.dump(index, handle, indent=2, sort_keys=True)
                handle.write("\n")
            Path(tmp_name).replace(self.index_file)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    # -- api keys ---------------------------------------------------------------
    def create_api_key(self, name: str) -> str:
        """Create a key; only its SHA-256 hash is stored. Shown once."""
        key = "nxr_" + secrets.token_urlsafe(32)
        with self._lock:
            index = self._read()
            index["api_keys"][hashlib.sha256(key.encode()).hexdigest()] = {
                "name": name,
                "created_at": _now().isoformat(),
            }
            self._write(index)
        return key

    def verify_api_key(self, key: str | None) -> bool:
        if not key:
            return False
        digest = hashlib.sha256(key.encode()).hexdigest()
        return any(secrets.compare_digest(digest, stored) for stored in self._read()["api_keys"])

    def has_api_keys(self) -> bool:
        return bool(self._read()["api_keys"])

    # -- publish / yank ------------------------------------------------------------
    def publish(
        self,
        metadata: dict[str, Any],
        artifact: bytes,
        filename: str = "package.zip",
        signing_key: str | bytes | None = None,
    ) -> dict[str, Any]:
        """Publish one immutable version. ``metadata`` is the manifest dict
        (name/version required) plus optional readme/featured fields.  A
        supplied ``checksum``/``signature`` is verified; with
        ``signing_key`` the registry signs (and verifies a supplied
        signature against it)."""
        name = str(metadata.get("name") or "").strip().lower()
        version = str(metadata.get("version") or "").strip()
        if not _NAME_RE.match(name):
            raise RegistryError(f"invalid package name {name!r}", status=422)
        try:
            Version.parse(version)
        except ValueError as exc:
            raise RegistryError(str(exc), status=422) from exc
        if not artifact:
            raise RegistryError("artifact is empty", status=422)
        dependencies = metadata.get("dependencies") or {}
        if not isinstance(dependencies, dict):
            raise RegistryError("dependencies must be an object", status=422)
        for dep_range in dependencies.values():
            try:
                validate_range(str(dep_range))
            except ValueError as exc:
                raise RegistryError(f"bad dependency range: {exc}", status=422) from exc
        digest = signing.checksum(artifact)
        supplied_checksum = metadata.get("checksum")
        if supplied_checksum and not signing.verify_checksum(artifact, str(supplied_checksum)):
            raise RegistryError("checksum mismatch: artifact does not match metadata", 422)
        signature = metadata.get("signature")
        if signing_key:
            expected = signing.sign(name, version, artifact, signing_key)
            if signature and not secrets.compare_digest(str(signature), expected):
                raise RegistryError("signature verification failed", status=422)
            signature = expected
        category = str(metadata.get("category") or "utilities").strip().lower()
        if category not in CATEGORIES:
            category = "other"
        record = {
            "name": name,
            "version": version,
            "description": str(metadata.get("description") or ""),
            "author": str(metadata.get("author") or ""),
            "category": category,
            "keywords": [str(k) for k in (metadata.get("keywords") or [])],
            "permissions": [str(p) for p in (metadata.get("permissions") or [])],
            "hooks": [str(h) for h in (metadata.get("hooks") or [])],
            "dependencies": {str(k): str(v) for k, v in dependencies.items()},
            "compatibility": dict(metadata.get("compatibility") or {}),
            "license": str(metadata.get("license") or "MIT"),
            "homepage": str(metadata.get("homepage") or ""),
            "readme": str(metadata.get("readme") or ""),
            "filename": Path(filename).name or "package.zip",
            "size": len(artifact),
            "checksum": digest,
            "signature": signature,
            "yanked": False,
            "yank_reason": "",
            "downloads": 0,
            "download_events": [],
            "published_at": _now().isoformat(),
        }
        with self._lock:
            index = self._read()
            package = index["packages"].setdefault(
                name,
                {
                    "name": name,
                    "versions": {},
                    "reviews": [],
                    "featured": bool(metadata.get("featured")),
                },
            )
            if version in package["versions"]:
                raise RegistryError(
                    f"{name} {version} is already published; versions are immutable",
                    status=409,
                )
            if metadata.get("featured") is not None:
                package["featured"] = bool(metadata["featured"])
            target = self.artifacts_dir / name / f"{version}.zip"
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
            try:
                with open(fd, "wb") as handle:
                    handle.write(artifact)
                Path(tmp_name).replace(target)
            except BaseException:
                Path(tmp_name).unlink(missing_ok=True)
                raise
            package["versions"][version] = record
            self._write(index)
        return self._public_record(record)

    def yank(self, name: str, version: str, reason: str = "") -> dict[str, Any]:
        with self._lock:
            index = self._read()
            record = self._record(index, name, version)
            record["yanked"] = True
            record["yank_reason"] = reason
            self._write(index)
            return self._public_record(record)

    # -- reads ---------------------------------------------------------------------
    def _record(self, index: dict[str, Any], name: str, version: str) -> dict[str, Any]:
        package = index["packages"].get(name)
        if package is None:
            raise RegistryError(f"package {name!r} not found", status=404)
        record = package["versions"].get(version)
        if record is None:
            raise RegistryError(f"package {name} {version} not found", status=404)
        return record

    @staticmethod
    def _public_record(record: dict[str, Any]) -> dict[str, Any]:
        public = {k: v for k, v in record.items() if k != "download_events"}
        return public

    def versions(self, name: str, include_yanked: bool = False) -> list[dict[str, Any]]:
        package = self._read()["packages"].get(name)
        if package is None:
            raise RegistryError(f"package {name!r} not found", status=404)
        records = [
            self._public_record(r)
            for r in package["versions"].values()
            if include_yanked or not r.get("yanked")
        ]
        return sorted(records, key=lambda r: Version.parse(r["version"]), reverse=True)

    def latest(self, name: str) -> dict[str, Any] | None:
        available = self.versions(name)
        return available[0] if available else None

    def get_version(self, name: str, version: str) -> dict[str, Any]:
        return self._public_record(self._record(self._read(), name, version))

    def download(
        self, name: str, version: str, allow_yanked: bool = False
    ) -> tuple[bytes, dict[str, Any]]:
        with self._lock:
            index = self._read()
            record = self._record(index, name, version)
            if record.get("yanked") and not allow_yanked:
                raise RegistryError(
                    f"{name} {version} was yanked"
                    + (f": {record['yank_reason']}" if record.get("yank_reason") else ""),
                    status=410,
                )
            target = self.artifacts_dir / name / f"{version}.zip"
            if not target.is_file():
                raise RegistryError(f"artifact for {name} {version} is missing", status=500)
            data = target.read_bytes()
            record["downloads"] = int(record.get("downloads") or 0) + 1
            events = record.setdefault("download_events", [])
            events.append(_now().isoformat())
            del events[:-_MAX_DOWNLOAD_EVENTS]
            self._write(index)
            return data, self._public_record(record)

    # -- search / marketplace data ---------------------------------------------------
    def _summary(self, package: dict[str, Any]) -> dict[str, Any] | None:
        available = [r for r in package["versions"].values() if not r.get("yanked")]
        if not available:
            return None
        latest = max(available, key=lambda r: Version.parse(r["version"]))
        reviews = package.get("reviews") or []
        rating = round(sum(r["rating"] for r in reviews) / len(reviews), 2) if reviews else None
        return {
            "name": package["name"],
            "version": latest["version"],
            "description": latest["description"],
            "author": latest["author"],
            "category": latest["category"],
            "keywords": latest["keywords"],
            "permissions": latest["permissions"],
            "downloads": sum(int(r.get("downloads") or 0) for r in package["versions"].values()),
            "rating": rating,
            "reviews": len(reviews),
            "featured": bool(package.get("featured")),
            "published_at": latest["published_at"],
        }

    def search(self, query: str = "", category: str | None = None) -> list[dict[str, Any]]:
        needle = query.strip().lower()
        results = []
        for package in self._read()["packages"].values():
            summary = self._summary(package)
            if summary is None:
                continue
            if category and summary["category"] != category.lower():
                continue
            haystack = " ".join(
                [
                    summary["name"],
                    summary["description"],
                    summary["author"],
                    " ".join(summary["keywords"]),
                ]
            ).lower()
            if needle and needle not in haystack:
                continue
            results.append(summary)
        return sorted(results, key=lambda s: (-s["downloads"], s["name"]))

    def categories(self) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for summary in self.search():
            counts[summary["category"]] = counts.get(summary["category"], 0) + 1
        return [{"name": name, "packages": counts.get(name, 0)} for name in CATEGORIES]

    def featured(self, limit: int = 10) -> list[dict[str, Any]]:
        flagged = [s for s in self.search() if s["featured"]]
        rest = [s for s in self.search() if not s["featured"]]
        return (flagged + rest)[:limit]

    def trending(self, limit: int = 10, days: int = 7) -> list[dict[str, Any]]:
        """Most downloads in the recent window (falls back to all-time)."""
        cutoff = _now() - timedelta(days=days)
        scores: dict[str, int] = {}
        for package in self._read()["packages"].values():
            total = 0
            for record in package["versions"].values():
                for event in record.get("download_events") or []:
                    try:
                        if datetime.fromisoformat(event) >= cutoff:
                            total += 1
                    except ValueError:
                        continue
            scores[package["name"]] = total
        summaries = self.search()
        summaries.sort(key=lambda s: (-scores.get(s["name"], 0), -s["downloads"], s["name"]))
        for summary in summaries:
            summary["recent_downloads"] = scores.get(summary["name"], 0)
        return summaries[:limit]

    def detail(self, name: str) -> dict[str, Any]:
        index = self._read()
        package = index["packages"].get(name)
        if package is None:
            raise RegistryError(f"package {name!r} not found", status=404)
        summary = self._summary(package)
        versions = self.versions(name, include_yanked=True)
        latest = self.latest(name)
        return {
            **(summary or {"name": name}),
            "versions": versions,
            "latest": latest,
            "readme": (latest or {}).get("readme", ""),
            "readme_html": render_readme((latest or {}).get("readme", "")),
            "reviews_list": list(package.get("reviews") or []),
        }

    def add_review(self, name: str, user: str, rating: int, text: str = "") -> dict[str, Any]:
        if not 1 <= int(rating) <= 5:
            raise RegistryError("rating must be between 1 and 5", status=422)
        with self._lock:
            index = self._read()
            package = index["packages"].get(name)
            if package is None:
                raise RegistryError(f"package {name!r} not found", status=404)
            review = {
                "user": str(user or "anonymous"),
                "rating": int(rating),
                "text": str(text or ""),
                "created_at": _now().isoformat(),
            }
            reviews = [r for r in package.get("reviews") or [] if r["user"] != review["user"]]
            reviews.append(review)
            package["reviews"] = reviews
            self._write(index)
        return review

    def stats(self) -> dict[str, Any]:
        index = self._read()
        packages = index["packages"]
        versions = [r for p in packages.values() for r in p["versions"].values()]
        return {
            "packages": len(packages),
            "versions": len(versions),
            "yanked": sum(1 for r in versions if r.get("yanked")),
            "downloads": sum(int(r.get("downloads") or 0) for r in versions),
            "reviews": sum(len(p.get("reviews") or []) for p in packages.values()),
        }

    def updates_available(self, installed: dict[str, str]) -> list[dict[str, Any]]:
        """installed: name -> version. Returns entries with a newer release."""
        updates = []
        for name, current in sorted(installed.items()):
            try:
                latest = self.latest(name)
            except RegistryError:
                continue
            if latest and Version.parse(latest["version"]) > Version.parse(current):
                updates.append({"name": name, "installed": current, "latest": latest["version"]})
        return updates
