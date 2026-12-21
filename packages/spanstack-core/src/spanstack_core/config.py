# Configuration: defaults, .env file and environment variables (env wins).
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from spanstack_core.errors import ConfigurationError

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _coerce(value: str) -> Any:
    lowered = value.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


class Config:
    """Simple typed configuration store.

    Keys are case-insensitive and stored upper-case. Environment variables
    with the configured prefix (default ``SPANSTACK_``) override file values.
    """

    def __init__(
        self,
        defaults: dict[str, Any] | None = None,
        env_prefix: str = "SPANSTACK_",
    ) -> None:
        self.env_prefix = env_prefix
        self._values: dict[str, Any] = {}
        for key, value in (defaults or {}).items():
            self.set(key, value)

    def set(self, key: str, value: Any) -> None:
        self._values[key.upper()] = value

    def get(self, key: str, default: Any = None) -> Any:
        env_key = f"{self.env_prefix}{key.upper()}"
        if env_key in os.environ:
            return _coerce(os.environ[env_key])
        return self._values.get(key.upper(), default)

    def require(self, key: str) -> Any:
        value = self.get(key)
        if value is None:
            raise ConfigurationError(f"Missing required configuration: {key}")
        return value

    def load_env_file(self, path: str | Path) -> int:
        """Load KEY=VALUE lines from a .env-style file. Returns count loaded."""
        env_path = Path(path)
        if not env_path.exists():
            return 0
        loaded = 0
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            self.set(key.strip(), _coerce(value.strip().strip("'\"")))
            loaded += 1
        return loaded

    def apply_profile(self, env: str) -> None:
        """Fill unset keys from an environment profile (see PROFILES)."""
        for key, value in profile_defaults(env).items():
            if key.upper() not in self._values:
                self.set(key, value)
        if "ENV" not in self._values:
            self.set("ENV", env)

    @property
    def env(self) -> str:
        return str(self.get("ENV", "production"))

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def debug(self) -> bool:
        return bool(self.get("DEBUG", False))

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None


# Environment profiles (brief §5.1): sensible defaults per environment.
# Explicit config values and SPANSTACK_* env vars always win over profiles.
PROFILES: dict[str, dict[str, Any]] = {
    "development": {"DEBUG": True, "MAINTENANCE_MODE": False, "LOG_LEVEL": "DEBUG"},
    "testing": {"DEBUG": True, "MAINTENANCE_MODE": False, "LOG_LEVEL": "WARNING"},
    "production": {"DEBUG": False, "MAINTENANCE_MODE": False, "LOG_LEVEL": "INFO"},
}


def profile_defaults(env: str) -> dict[str, Any]:
    """Defaults for an environment name; unknown names get production-safe values."""
    return dict(PROFILES.get(env.lower(), PROFILES["production"]))
