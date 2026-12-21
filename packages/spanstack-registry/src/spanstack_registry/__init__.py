"""Spanstack package registry + marketplace (Milestone 12).

Publish/search/download/install with SHA-256 checksums, HMAC-SHA256
signatures, immutable versions, yanks, API-key auth for private
registries, semver dependency resolution and a lockfile.  Stdlib-only;
local-directory and HTTP transports.  A hosted public registry is
PLANNED.  See ``docs/plugins-registry.md``.
"""

from spanstack_registry.client import (
    ConflictError,
    RegistryClient,
    build_artifact,
    package_install,
    package_list,
    package_publish,
    package_remove,
    package_search,
    package_update,
    read_lockfile,
    resolve_dependencies,
)
from spanstack_registry.marketplace import Marketplace
from spanstack_registry.server import create_registry_app, serve_registry
from spanstack_registry.signing import checksum, sign, verify, verify_checksum
from spanstack_registry.store import CATEGORIES, RegistryError, RegistryStore, render_readme
from spanstack_registry.version import Version, satisfies

__version__ = "0.24.0-alpha"

__all__ = [
    "CATEGORIES",
    "ConflictError",
    "Marketplace",
    "RegistryClient",
    "RegistryError",
    "RegistryStore",
    "Version",
    "__version__",
    "build_artifact",
    "checksum",
    "create_registry_app",
    "package_install",
    "package_list",
    "package_publish",
    "package_remove",
    "package_search",
    "package_update",
    "read_lockfile",
    "render_readme",
    "resolve_dependencies",
    "satisfies",
    "serve_registry",
    "sign",
    "verify",
    "verify_checksum",
]
