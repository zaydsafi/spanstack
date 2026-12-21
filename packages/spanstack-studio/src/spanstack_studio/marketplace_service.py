# Studio Marketplace service (Milestone 12): /api/marketplace/* backend.
#
# Browses a registry (local directory by default at
# ``<workspace>/.spanstack/registry``, or an http(s) registry URL passed to
# ``create_studio_app(marketplace_registry=...)``) and installs packages
# into ``<workspace>/plugins`` with the lockfile at
# ``<workspace>/spanstack-lock.json`` — workspace-confined by construction
# (package names are validated slugs in spanstack-registry).
#
# spanstack-registry / spanstack-plugins are imported lazily, like spanstack-data:
# Studio still starts without them and these routes answer 501.
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from spanstack_studio.errors import StudioError

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _registry_module() -> Any:
    try:
        import spanstack_registry
    except ImportError as exc:
        raise StudioError(
            "spanstack-registry package is not installed; the Marketplace view "
            "is unavailable (install the spanstack-registry workspace package)",
            status=501,
        ) from exc
    return spanstack_registry


def marketplace_available() -> bool:
    try:
        import spanstack_registry  # noqa: F401
    except ImportError:
        return False
    return True


class MarketplaceService:
    """One workspace + one registry (local dir default, or URL)."""

    def __init__(self, workspace_root: Path | str, registry: str | Path | None = None) -> None:
        self.workspace_root = Path(workspace_root)
        self.registry = (
            str(registry)
            if registry is not None
            else str(self.workspace_root / ".spanstack" / "registry")
        )

    def _marketplace(self) -> Any:
        module = _registry_module()
        return module.Marketplace(self.registry, project_dir=self.workspace_root)

    @staticmethod
    def _call(action: Any) -> Any:
        module = _registry_module()
        try:
            return action()
        except module.RegistryError as exc:
            raise StudioError(exc.message, status=exc.status) from exc

    @staticmethod
    def _check_name(name: str) -> str:
        slug = str(name or "").strip().lower()
        if not _NAME_RE.match(slug):
            raise StudioError(f"invalid package name {name!r}", status=422)
        return slug

    def info(self) -> dict[str, Any]:
        return {
            "available": marketplace_available(),
            "registry": self.registry,
            "hosted_public_registry": "PLANNED",
        }

    def browse(
        self, query: str = "", category: str | None = None, sort: str = "downloads"
    ) -> dict[str, Any]:
        market = self._marketplace()
        return self._call(lambda: market.browse(query=query, category=category, sort=sort))

    def detail(self, name: str) -> dict[str, Any]:
        slug = self._check_name(name)
        market = self._marketplace()
        return self._call(lambda: {"package": market.detail(slug)})

    def install(
        self, name: str, version_range: str | None = None, enable: bool = False
    ) -> dict[str, Any]:
        slug = self._check_name(name)
        market = self._marketplace()
        result = self._call(
            lambda: market.install(slug, version_range=version_range, enable=enable)
        )
        return {**result, "installed_packages": self.installed()["packages"]}

    def installed(self) -> dict[str, Any]:
        market = self._marketplace()
        return self._call(lambda: {"packages": market.installed()})

    def updates(self) -> dict[str, Any]:
        market = self._marketplace()
        return self._call(lambda: {"updates": market.updates()})

    def rate(self, name: str, user: str, rating: int, text: str = "") -> dict[str, Any]:
        slug = self._check_name(name)
        market = self._marketplace()
        return self._call(lambda: {"review": market.rate(slug, user or "studio", rating, text)})
