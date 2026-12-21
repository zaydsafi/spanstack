"""sitemap.xml generation, including index splitting for large URL sets."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from ._util import esc_text, require_absolute_url
from .errors import InvalidSeoError

CHANGEFREQUENCIES = ("always", "hourly", "daily", "weekly", "monthly", "yearly", "never")
#: Protocol limit per sitemap file (sitemaps.org); also 50MB uncompressed.
MAX_URLS_PER_SITEMAP = 50_000
_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _format_lastmod(value: date | datetime | str) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:  # accept ISO date or datetime strings, re-emit normalized
        return date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text).isoformat()
    except ValueError:
        raise InvalidSeoError(f"lastmod must be a date/datetime/ISO string: {value!r}") from None


@dataclass(frozen=True)
class SitemapUrl:
    """One ``<url>`` entry. ``loc`` must be an absolute http(s) URL."""

    loc: str
    lastmod: date | datetime | str | None = None
    changefreq: str | None = None
    priority: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "loc", require_absolute_url(self.loc, "sitemap loc"))
        if self.changefreq is not None and self.changefreq not in CHANGEFREQUENCIES:
            raise InvalidSeoError(
                f"changefreq must be one of {CHANGEFREQUENCIES}, got {self.changefreq!r}"
            )
        if self.priority is not None and not 0.0 <= self.priority <= 1.0:
            raise InvalidSeoError(f"priority must be 0.0..1.0, got {self.priority}")

    def to_xml(self) -> str:
        lines = ["  <url>", f"    <loc>{esc_text(self.loc)}</loc>"]
        if self.lastmod is not None:
            lines.append(f"    <lastmod>{esc_text(_format_lastmod(self.lastmod))}</lastmod>")
        if self.changefreq is not None:
            lines.append(f"    <changefreq>{self.changefreq}</changefreq>")
        if self.priority is not None:
            lines.append(f"    <priority>{self.priority:.1f}</priority>")
        lines.append("  </url>")
        return "\n".join(lines)


@dataclass(frozen=True)
class SitemapRef:
    """One ``<sitemap>`` entry of a sitemap index."""

    loc: str
    lastmod: date | datetime | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "loc", require_absolute_url(self.loc, "sitemap index loc"))


def _as_url(item: SitemapUrl | str) -> SitemapUrl:
    return item if isinstance(item, SitemapUrl) else SitemapUrl(loc=str(item))


def build_sitemap(urls: Iterable[SitemapUrl | str]) -> str:
    """Build one ``sitemap.xml`` document (XML-escaped)."""
    entries = [_as_url(u) for u in urls]
    if len(entries) > MAX_URLS_PER_SITEMAP:
        raise InvalidSeoError(
            f"{len(entries)} URLs exceed the {MAX_URLS_PER_SITEMAP} per-file limit; "
            "use build_sitemap_files() to split with an index"
        )
    body = "\n".join(entry.to_xml() for entry in entries)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{_NS}">\n{body}\n</urlset>\n'
        if body
        else f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{_NS}"/>\n'
    )


def build_sitemap_index(sitemaps: Iterable[SitemapRef | str]) -> str:
    """Build a sitemap index document referencing child sitemaps."""
    refs = [s if isinstance(s, SitemapRef) else SitemapRef(loc=str(s)) for s in sitemaps]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<sitemapindex xmlns="{_NS}">',
    ]
    for ref in refs:
        lines.append("  <sitemap>")
        lines.append(f"    <loc>{esc_text(ref.loc)}</loc>")
        if ref.lastmod is not None:
            lines.append(f"    <lastmod>{esc_text(_format_lastmod(ref.lastmod))}</lastmod>")
        lines.append("  </sitemap>")
    lines.append("</sitemapindex>")
    return "\n".join(lines) + "\n"


def build_sitemap_files(
    urls: Sequence[SitemapUrl | str],
    base_url: str,
    *,
    max_urls: int = MAX_URLS_PER_SITEMAP,
) -> dict[str, str]:
    """Build sitemap file(s) to serve under ``base_url``.

    Returns ``{"sitemap.xml": ...}`` when everything fits in one file, or
    ``{"sitemap-index.xml": ..., "sitemap-1.xml": ..., ...}`` when the URL
    count exceeds ``max_urls`` (index locs point at ``base_url`` + filename).
    """
    if max_urls < 1:
        raise InvalidSeoError(f"max_urls must be >= 1, got {max_urls}")
    base = require_absolute_url(base_url, "base_url").rstrip("/")
    entries = [_as_url(u) for u in urls]
    if len(entries) <= max_urls:
        return {"sitemap.xml": build_sitemap(entries)}
    chunks = [entries[i : i + max_urls] for i in range(0, len(entries), max_urls)]
    files: dict[str, str] = {}
    refs: list[SitemapRef] = []
    for number, chunk in enumerate(chunks, start=1):
        name = f"sitemap-{number}.xml"
        files[name] = build_sitemap(chunk)
        refs.append(SitemapRef(loc=f"{base}/{name}"))
    return {"sitemap-index.xml": build_sitemap_index(refs), **files}
