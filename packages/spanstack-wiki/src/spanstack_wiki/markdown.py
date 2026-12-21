"""XSS-safe markdown-subset renderer, TOC and wikilink extraction.

Safety model: the *entire* input is HTML-escaped first, then a small set of
markdown constructs is turned into tags we generate ourselves. Raw HTML in
the source therefore can never reach the output as markup. Link targets are
additionally restricted to safe schemes (``http``, ``https``, ``mailto``,
site-relative ``/``/``#``/``./``/``../`` and scheme-less relative paths);
anything else (``javascript:``, ``data:``, ``vbscript:``, control-character
obfuscations, ...) renders as plain link text with no ``href``.

Supported subset: ATX headings, paragraphs, bold/italic, inline code,
fenced code blocks, unordered/ordered lists, blockquotes, horizontal
rules, links and ``[[wikilinks]]`` (``[[slug]]`` / ``[[slug|label]]``).
This is deliberately not CommonMark: no tables, images, reference links,
setext headings, nested lists or raw-HTML passthrough.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

from .errors import InvalidPageError

_SAFE_SCHEMES = frozenset({"http", "https", "mailto"})
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_UL_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_WIKILINK_RE = re.compile(r"\[\[([^\[\]|]+)(?:\|([^\[\]]+))?\]\]")
_LINK_RE = re.compile(r"\[([^\[\]]+)\]\(([^()\s]+)\)")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1")
_ITALIC_RE = re.compile(r"(\*|_)([^*_]+?)\1")
_SLUG_OK_RE = re.compile(r"^[\w]+(?:-[\w]+)*$", re.UNICODE)


def slugify(text: str) -> str:
    """Turn a title into a slug, keeping Unicode letters/digits.

    ``"Café Über!"`` -> ``"café-über"``; runs of anything else become one
    hyphen. Raises :class:`InvalidPageError` if nothing usable remains.
    """
    if not isinstance(text, str):
        raise InvalidPageError("slug source must be a string")
    normalized = unicodedata.normalize("NFC", text).strip().lower()
    slug = re.sub(r"[^\w]+", "-", normalized, flags=re.UNICODE).strip("-_")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug:
        raise InvalidPageError(f"cannot derive a slug from {text!r}")
    return slug


def validate_slug(slug: str) -> str:
    """Return ``slug`` unchanged if it is a valid slug, else raise."""
    if not isinstance(slug, str) or not _SLUG_OK_RE.match(slug):
        raise InvalidPageError(f"invalid slug: {slug!r}")
    return slug


@dataclass(frozen=True)
class TocEntry:
    """One heading in a table of contents."""

    level: int
    text: str
    anchor: str

    def to_dict(self) -> dict:
        return {"level": self.level, "text": self.text, "anchor": self.anchor}


def _plain(text: str) -> str:
    """Strip inline markdown markers for TOC/anchor text."""
    text = _WIKILINK_RE.sub(lambda m: m.group(2) or m.group(1), text)
    text = _LINK_RE.sub(lambda m: m.group(1), text)
    return re.sub(r"[*_`]", "", text).strip()


def extract_toc(body: str) -> list[TocEntry]:
    """Extract headings (outside fenced code) as TOC entries.

    Anchors are slugified heading text, de-duplicated with ``-2``, ``-3``...
    """
    entries: list[TocEntry] = []
    seen: dict[str, int] = {}
    in_fence = False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(line)
        if not match:
            continue
        text = _plain(match.group(2))
        if not text:
            continue
        try:
            base = slugify(text)
        except InvalidPageError:
            base = "section"
        seen[base] = seen.get(base, 0) + 1
        anchor = base if seen[base] == 1 else f"{base}-{seen[base]}"
        entries.append(TocEntry(level=len(match.group(1)), text=text, anchor=anchor))
    return entries


def extract_wikilinks(body: str) -> list[str]:
    """Slugs referenced by ``[[wikilinks]]`` in order, de-duplicated.

    Links inside fenced code blocks and inline code spans are ignored.
    Targets are slugified so ``[[My Page]]`` references ``my-page``.
    """
    slugs: list[str] = []
    in_fence = False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = _CODE_SPAN_RE.sub("", line)
        for match in _WIKILINK_RE.finditer(line):
            try:
                slug = slugify(match.group(1).strip())
            except InvalidPageError:
                continue
            if slug not in slugs:
                slugs.append(slug)
    return slugs


def _safe_url(url: str) -> str | None:
    """Return ``url`` if its scheme is safe, else ``None``.

    ``url`` arrives HTML-escaped; unescape for the scheme check so entity
    obfuscation cannot smuggle a scheme past, and reject any whitespace or
    control characters anywhere in the target.
    """
    raw = html.unescape(url).strip()
    if not raw or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    if raw.startswith(("#", "/", "./", "../")):
        return raw
    scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", raw)
    if scheme_match:
        return raw if scheme_match.group(1).lower() in _SAFE_SCHEMES else None
    return raw  # scheme-less relative path


def _inline(escaped: str, link_resolver: Callable[[str], str | None] | None) -> str:
    """Apply inline markup to already-escaped text."""
    placeholders: list[str] = []

    def stash(rendered: str) -> str:
        placeholders.append(rendered)
        return f"\x00{len(placeholders) - 1}\x00"

    def code_sub(match: re.Match) -> str:
        return stash(f"<code>{match.group(1)}</code>")

    def wikilink_sub(match: re.Match) -> str:
        target_raw = html.unescape(match.group(1)).strip()
        label = match.group(2).strip() if match.group(2) else match.group(1).strip()
        try:
            slug = slugify(target_raw)
        except InvalidPageError:
            return stash(label)
        if link_resolver is not None:
            url = link_resolver(slug)
            if url is None:
                return stash(f'<span class="wikilink-missing">{label}</span>')
            safe = _safe_url(html.escape(url, quote=True))
            if safe is None:
                return stash(f'<span class="wikilink-missing">{label}</span>')
            href = html.escape(safe, quote=True)
        else:
            href = f"/wiki/{quote(slug, safe='')}"
        return stash(f'<a class="wikilink" href="{href}">{label}</a>')

    def link_sub(match: re.Match) -> str:
        label, url = match.group(1), match.group(2)
        safe = _safe_url(url)
        if safe is None:
            return stash(label)
        href = html.escape(safe, quote=True)
        rel = ' rel="noopener noreferrer"' if safe.lower().startswith(("http:", "https:")) else ""
        return stash(f'<a href="{href}"{rel}>{label}</a>')

    text = _CODE_SPAN_RE.sub(code_sub, escaped)
    text = _WIKILINK_RE.sub(wikilink_sub, text)
    text = _LINK_RE.sub(link_sub, text)
    text = _BOLD_RE.sub(r"<strong>\2</strong>", text)
    text = _ITALIC_RE.sub(r"<em>\2</em>", text)
    for index, rendered in enumerate(placeholders):
        text = text.replace(f"\x00{index}\x00", rendered)
    return text


def render_markdown(
    body: str,
    *,
    link_resolver: Callable[[str], str | None] | None = None,
) -> str:
    """Render the markdown subset to XSS-safe HTML.

    ``link_resolver(slug)`` may return a URL for a wikilink, or ``None`` to
    render it as a ``wikilink-missing`` span. Without a resolver wikilinks
    point at ``/wiki/<slug>``.
    """
    if not isinstance(body, str):
        raise InvalidPageError("page body must be a string")
    body = body.replace("\x00", "")  # placeholder sentinel must not be forgeable
    toc_anchors = iter(entry.anchor for entry in extract_toc(body))
    lines = body.splitlines()
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1  # closing fence (or EOF)
            blocks.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            anchor = next(toc_anchors, slugify(_plain(heading.group(2)) or "section"))
            content = _inline(html.escape(heading.group(2)), link_resolver)
            blocks.append(f'<h{level} id="{html.escape(anchor, quote=True)}">{content}</h{level}>')
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            blocks.append("<hr>")
            i += 1
            continue
        if stripped.startswith(">"):
            quote_lines: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            inner = _inline(html.escape(" ".join(quote_lines)), link_resolver)
            blocks.append(f"<blockquote><p>{inner}</p></blockquote>")
            continue
        list_match = _UL_RE.match(line) or _OL_RE.match(line)
        if list_match:
            ordered = bool(_OL_RE.match(line))
            items: list[str] = []
            pattern = _OL_RE if ordered else _UL_RE
            while i < len(lines):
                item = pattern.match(lines[i])
                if not item:
                    break
                items.append(f"<li>{_inline(html.escape(item.group(1)), link_resolver)}</li>")
                i += 1
            tag = "ol" if ordered else "ul"
            blocks.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        paragraph: list[str] = []
        while i < len(lines) and lines[i].strip():
            if paragraph and (
                _HEADING_RE.match(lines[i])
                or _UL_RE.match(lines[i])
                or _OL_RE.match(lines[i])
                or lines[i].strip().startswith(("```", ">"))
            ):
                break
            paragraph.append(lines[i].strip())
            i += 1
        blocks.append(f"<p>{_inline(html.escape(' '.join(paragraph)), link_resolver)}</p>")
    return "\n".join(blocks)
