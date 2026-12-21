"""Meta tag, OpenGraph and Twitter Card builders (attribute-escaped)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ._util import esc_attr, esc_text, require_absolute_url, require_text
from .errors import InvalidSeoError

TWITTER_CARDS = ("summary", "summary_large_image", "app", "player")


def _meta(attr: str, name: str, content: object) -> str:
    return f'<meta {attr}="{esc_attr(name)}" content="{esc_attr(content)}">'


def title_tag(title: str) -> str:
    return f"<title>{esc_text(require_text(title, 'title'))}</title>"


def meta_tags(
    *,
    title: str | None = None,
    description: str | None = None,
    canonical: str | None = None,
    robots: str | None = None,
    keywords: Sequence[str] | str | None = None,
    author: str | None = None,
    charset: str | None = "utf-8",
    viewport: str | None = "width=device-width, initial-scale=1",
    hreflang: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
) -> str:
    """Build the standard <head> meta block, one tag per line.

    ``hreflang`` maps language codes (plus optional ``x-default``) to
    absolute alternate URLs. All values are escaped.
    """
    lines: list[str] = []
    if charset:
        lines.append(f'<meta charset="{esc_attr(charset)}">')
    if viewport:
        lines.append(_meta("name", "viewport", viewport))
    if title is not None:
        lines.append(title_tag(title))
    if description is not None:
        lines.append(_meta("name", "description", require_text(description, "description")))
    if keywords:
        joined = keywords if isinstance(keywords, str) else ", ".join(keywords)
        lines.append(_meta("name", "keywords", joined))
    if author:
        lines.append(_meta("name", "author", author))
    if robots:
        lines.append(_meta("name", "robots", robots))
    if canonical is not None:
        url = require_absolute_url(canonical, "canonical URL")
        lines.append(f'<link rel="canonical" href="{esc_attr(url)}">')
    if hreflang:
        items = hreflang.items() if isinstance(hreflang, Mapping) else hreflang
        for lang, url in items:
            if not lang or any(c in lang for c in ' \t\r\n"<>'):
                raise InvalidSeoError(f"invalid hreflang code: {lang!r}")
            alternate = require_absolute_url(url, f"hreflang {lang} URL")
            lines.append(
                f'<link rel="alternate" hreflang="{esc_attr(lang)}" href="{esc_attr(alternate)}">'
            )
    return "\n".join(lines)


def open_graph(
    *,
    title: str,
    type: str = "website",
    url: str | None = None,
    description: str | None = None,
    image: str | None = None,
    image_alt: str | None = None,
    site_name: str | None = None,
    locale: str | None = None,
    extra: Mapping[str, str] | None = None,
) -> str:
    """OpenGraph ``og:*`` tags. ``url``/``image`` must be absolute."""
    lines = [_meta("property", "og:title", require_text(title, "og:title"))]
    lines.append(_meta("property", "og:type", require_text(type, "og:type")))
    if url is not None:
        lines.append(_meta("property", "og:url", require_absolute_url(url, "og:url")))
    if description is not None:
        lines.append(_meta("property", "og:description", description))
    if image is not None:
        lines.append(_meta("property", "og:image", require_absolute_url(image, "og:image")))
        if image_alt is not None:
            lines.append(_meta("property", "og:image:alt", image_alt))
    if site_name:
        lines.append(_meta("property", "og:site_name", site_name))
    if locale:
        lines.append(_meta("property", "og:locale", locale))
    for key, value in (extra or {}).items():
        name = key if key.startswith("og:") else f"og:{key}"
        lines.append(_meta("property", name, value))
    return "\n".join(lines)


def twitter_card(
    *,
    card: str = "summary_large_image",
    title: str | None = None,
    description: str | None = None,
    image: str | None = None,
    image_alt: str | None = None,
    site: str | None = None,
    creator: str | None = None,
) -> str:
    """Twitter Card ``twitter:*`` tags."""
    if card not in TWITTER_CARDS:
        raise InvalidSeoError(f"twitter card must be one of {TWITTER_CARDS}, got {card!r}")
    lines = [_meta("name", "twitter:card", card)]
    if title is not None:
        lines.append(_meta("name", "twitter:title", title))
    if description is not None:
        lines.append(_meta("name", "twitter:description", description))
    if image is not None:
        lines.append(_meta("name", "twitter:image", require_absolute_url(image, "twitter:image")))
        if image_alt is not None:
            lines.append(_meta("name", "twitter:image:alt", image_alt))
    if site:
        lines.append(_meta("name", "twitter:site", site))
    if creator:
        lines.append(_meta("name", "twitter:creator", creator))
    return "\n".join(lines)
