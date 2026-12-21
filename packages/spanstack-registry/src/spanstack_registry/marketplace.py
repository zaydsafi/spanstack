# Marketplace backend logic over a registry (local store or client).
#
# Categories, ratings/reviews, featured/trending (from download stats),
# sanitized package detail and updates-available checks.  This is the
# layer Studio's /api/marketplace/* endpoints call; a hosted public
# marketplace is PLANNED (see docs/plugins-registry.md).
from __future__ import annotations

from pathlib import Path
from typing import Any

from spanstack_registry.client import RegistryClient
from spanstack_registry.store import CATEGORIES, RegistryError, RegistryStore

__all__ = ["Marketplace"]


class Marketplace:
    """Browse/detail/install facade for one registry + one project."""

    def __init__(
        self,
        registry: str | Path,
        project_dir: Path | str | None = None,
        api_key: str | None = None,
        signing_key: str | bytes | None = None,
    ) -> None:
        self.client = RegistryClient(registry, api_key=api_key, signing_key=signing_key)
        self.project_dir = Path(project_dir) if project_dir is not None else None

    @property
    def store(self) -> RegistryStore | None:
        return self.client.store

    def browse(
        self,
        query: str = "",
        category: str | None = None,
        sort: str = "downloads",
    ) -> dict[str, Any]:
        packages = self.client.search(query, category)
        if sort == "rating":
            packages.sort(key=lambda p: (-(p.get("rating") or 0), p["name"]))
        elif sort == "name":
            packages.sort(key=lambda p: p["name"])
        elif sort == "recent":
            packages.sort(key=lambda p: p.get("published_at") or "", reverse=True)
        installed = {e["name"]: e["version"] for e in self.installed()}
        for package in packages:
            package["installed_version"] = installed.get(package["name"])
        return {
            "packages": packages,
            "categories": self.categories(),
            "featured": self.featured(),
            "trending": self.trending(),
        }

    def categories(self) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.categories()
        counts: dict[str, int] = {}
        for package in self.client.search():
            counts[package["category"]] = counts.get(package["category"], 0) + 1
        return [{"name": name, "packages": counts.get(name, 0)} for name in CATEGORIES]

    def featured(self, limit: int = 10) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.featured(limit)
        packages = self.client.search()
        flagged = [p for p in packages if p.get("featured")]
        rest = [p for p in packages if not p.get("featured")]
        return (flagged + rest)[:limit]

    def trending(self, limit: int = 10) -> list[dict[str, Any]]:
        if self.store is not None:
            return self.store.trending(limit)
        return self.client.search()[:limit]  # server orders by downloads

    def detail(self, name: str) -> dict[str, Any]:
        detail = self.client.detail(name)
        installed = {e["name"]: e["version"] for e in self.installed()}
        detail["installed_version"] = installed.get(name)
        return detail

    def rate(self, name: str, user: str, rating: int, text: str = "") -> dict[str, Any]:
        if self.store is None:
            # Remote registries accept reviews over HTTP.
            result = self.client._json(
                "POST",
                f"/registry/packages/{name}/reviews",
                {"user": user, "rating": rating, "text": text},
            )
            return result["review"]
        return self.store.add_review(name, user, rating, text)

    def installed(self) -> list[dict[str, Any]]:
        if self.project_dir is None:
            return []
        return self.client.list_installed(self.project_dir)

    def updates(self) -> list[dict[str, Any]]:
        if self.project_dir is None:
            return []
        return self.client.updates(self.project_dir)

    def install(
        self,
        name: str,
        version_range: str | None = None,
        enable: bool = False,
    ) -> dict[str, Any]:
        if self.project_dir is None:
            raise RegistryError("marketplace has no project directory", status=500)
        return self.client.install(
            name, self.project_dir, version_range=version_range, enable=enable
        )
