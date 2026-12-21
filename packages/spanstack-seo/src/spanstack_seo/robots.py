"""robots.txt builder."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ._util import require_absolute_url
from .errors import InvalidSeoError


def _check_path(value: str, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidSeoError(f"{what} path must be a non-empty string")
    if any(c in value for c in "\r\n"):
        raise InvalidSeoError(f"{what} path must not contain newlines: {value!r}")
    if not value.startswith(("/", "*")):
        raise InvalidSeoError(f"{what} path must start with '/' or '*': {value!r}")
    return value


@dataclass(frozen=True)
class RobotsRule:
    """One user-agent group: Allow/Disallow paths and optional crawl-delay."""

    user_agent: str = "*"
    allow: tuple[str, ...] = ()
    disallow: tuple[str, ...] = ()
    crawl_delay: float | None = None

    def __post_init__(self) -> None:
        if not self.user_agent or any(c in self.user_agent for c in "\r\n:"):
            raise InvalidSeoError(f"invalid user_agent: {self.user_agent!r}")
        object.__setattr__(self, "allow", tuple(_check_path(p, "Allow") for p in self.allow))
        object.__setattr__(
            self, "disallow", tuple(_check_path(p, "Disallow") for p in self.disallow)
        )
        if self.crawl_delay is not None and self.crawl_delay < 0:
            raise InvalidSeoError(f"crawl_delay must be >= 0, got {self.crawl_delay}")


def build_robots(
    rules: Iterable[RobotsRule] = (),
    *,
    sitemaps: Iterable[str] = (),
) -> str:
    """Build robots.txt content. Defaults to allow-all when no rules given."""
    groups = list(rules) or [RobotsRule()]
    blocks: list[str] = []
    for rule in groups:
        lines = [f"User-agent: {rule.user_agent}"]
        lines.extend(f"Allow: {path}" for path in rule.allow)
        lines.extend(f"Disallow: {path}" for path in rule.disallow)
        if not rule.allow and not rule.disallow:
            lines.append("Disallow:")  # empty Disallow = allow everything
        if rule.crawl_delay is not None:
            delay = rule.crawl_delay
            lines.append(f"Crawl-delay: {int(delay) if delay == int(delay) else delay}")
        blocks.append("\n".join(lines))
    sitemap_lines = [f"Sitemap: {require_absolute_url(url, 'sitemap URL')}" for url in sitemaps]
    if sitemap_lines:
        blocks.append("\n".join(sitemap_lines))
    return "\n\n".join(blocks) + "\n"
