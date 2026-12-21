"""Provider configuration and registry.

Keys come from environment variables only in normal use:

- ``SPANSTACK_AI_PROVIDER`` (default ``local``), ``SPANSTACK_AI_MODEL``,
  ``SPANSTACK_AI_BASE_URL``, ``SPANSTACK_AI_API_KEY_ENV`` (name of the env var that
  holds the key), ``SPANSTACK_AI_TIMEOUT``.
- Per-provider default key env vars: ``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``,
  ``GEMINI_API_KEY`` (or ``GOOGLE_API_KEY``), ``MISTRAL_API_KEY``,
  ``GROQ_API_KEY``, ``COHERE_API_KEY``, ``HF_TOKEN``/``HUGGINGFACE_API_KEY``.
  Ollama / LM Studio / llama.cpp / local need no key.

An explicit ``api_key=`` is accepted for tests/programmatic use but is masked
in reprs/logs and should not be committed or hard-coded in applications.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spanstack_ai.security import mask_secret
from spanstack_ai.types import BaseProvider, Transport

# provider name -> env vars checked (in order) for its API key
PROVIDER_KEY_ENV: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "openai-compatible": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "mistral": ("MISTRAL_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "cohere": ("COHERE_API_KEY",),
    "huggingface": ("HF_TOKEN", "HUGGINGFACE_API_KEY"),
    "ollama": (),
    "lmstudio": (),
    "llamacpp": (),
    "local": (),
}


@dataclass
class ProviderConfig:
    provider: str = "local"
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    api_key: str | None = field(default=None, repr=False)
    timeout: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:
        return (
            f"ProviderConfig(provider={self.provider!r}, model={self.model!r}, "
            f"base_url={self.base_url!r}, api_key_env={self.api_key_env!r}, "
            f"api_key={mask_secret(self.api_key)!r}, timeout={self.timeout!r})"
        )

    def resolve_api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        if self.api_key:
            return self.api_key
        env = os.environ if environ is None else environ
        names = (self.api_key_env,) if self.api_key_env else PROVIDER_KEY_ENV.get(self.provider, ())
        for name in names:
            if name and env.get(name):
                return env[name]
        return None

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, prefix: str = "SPANSTACK_AI_"
    ) -> ProviderConfig:
        env = os.environ if environ is None else environ
        timeout = env.get(prefix + "TIMEOUT")
        return cls(
            provider=env.get(prefix + "PROVIDER", "local"),
            model=env.get(prefix + "MODEL") or None,
            base_url=env.get(prefix + "BASE_URL") or None,
            api_key_env=env.get(prefix + "API_KEY_ENV") or None,
            timeout=float(timeout) if timeout else None,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ProviderConfig:
        known = {"provider", "model", "base_url", "api_key_env", "api_key", "timeout"}
        kwargs = {k: v for k, v in data.items() if k in known}
        extra = {k: v for k, v in data.items() if k not in known}
        return cls(**kwargs, extra=extra)


def load_config_file(path: str | Path) -> ProviderConfig:
    """Load a TOML config: ``[ai]`` table (or top-level keys). No literal keys
    are required; use ``api_key_env`` to name the env var holding the key."""
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    section = data.get("ai", data)
    return ProviderConfig.from_dict(section)


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
ProviderFactory = Callable[[ProviderConfig, "Transport | None"], BaseProvider]
_REGISTRY: dict[str, ProviderFactory] = {}


def register_provider(name: str, factory: ProviderFactory) -> None:
    _REGISTRY[name.lower()] = factory


def list_providers() -> list[str]:
    _ensure_builtins()
    return sorted(_REGISTRY)


def create_provider(
    config: ProviderConfig | str | Mapping[str, Any] | None = None,
    *,
    transport: Transport | None = None,
    environ: Mapping[str, str] | None = None,
) -> BaseProvider:
    """Build a provider from a name, dict, ProviderConfig, or env (None)."""
    _ensure_builtins()
    if config is None:
        cfg = ProviderConfig.from_env(environ)
    elif isinstance(config, str):
        cfg = ProviderConfig(provider=config)
    elif isinstance(config, Mapping):
        cfg = ProviderConfig.from_dict(config)
    else:
        cfg = config
    factory = _REGISTRY.get(cfg.provider.lower())
    if factory is None:
        raise ValueError(
            f"unknown AI provider {cfg.provider!r}; known: {', '.join(list_providers())}"
        )
    return factory(cfg, transport)


def _ensure_builtins() -> None:
    if _REGISTRY:
        return
    from spanstack_ai import providers as p
    from spanstack_ai.local import LocalProvider

    def http(cls: type) -> ProviderFactory:
        def factory(cfg: ProviderConfig, transport: Transport | None) -> BaseProvider:
            return cls(
                api_key=cfg.resolve_api_key(),
                model=cfg.model,
                base_url=cfg.base_url,
                transport=transport,
                timeout=cfg.timeout,
                **cfg.extra,
            )

        return factory

    register_provider("openai", http(p.OpenAIProvider))
    register_provider("openai-compatible", http(p.OpenAICompatibleProvider))
    register_provider("anthropic", http(p.AnthropicProvider))
    register_provider("gemini", http(p.GeminiProvider))
    register_provider("mistral", http(p.MistralProvider))
    register_provider("groq", http(p.GroqProvider))
    register_provider("cohere", http(p.CohereProvider))
    register_provider("ollama", http(p.OllamaProvider))
    register_provider("lmstudio", http(p.LMStudioProvider))
    register_provider("llamacpp", http(p.LlamaCppProvider))
    register_provider("huggingface", http(p.HuggingFaceProvider))

    def local_factory(cfg: ProviderConfig, transport: Transport | None) -> BaseProvider:
        return LocalProvider(model=cfg.model, **cfg.extra)

    register_provider("local", local_factory)
