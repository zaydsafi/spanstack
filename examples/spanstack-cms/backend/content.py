# Content engine for Spanstack CMS: slugify, excerpt, reading time and an
# XSS-safe Markdown subset renderer.
#
# Security rule: raw HTML in Markdown is NEVER passed through. Every text
# node is HTML-escaped first; only the tags this module generates itself
# (headings, paragraphs, lists, emphasis, code, blockquote, links/images
# with an http/https/mailto/relative URL allowlist) appear in the output.
from __future__ import annotations

import html
import re
import unicodedata

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SAFE_URL_RE = re.compile(r"^(https?://|mailto:|/|#)", re.IGNORECASE)


def slugify(text: str, *, fallback: str = "item") -> str:
    """URL-safe slug: ASCII-folded, lowercase, hyphen separated."""
    folded = unicodedata.normalize("NFKD", text or "")
    ascii_text = folded.encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_RE.sub("-", ascii_text).strip("-")[:180].strip("-")
    return slug or fallback


def plain_text(markdown: str) -> str:
    """Strip Markdown syntax down to readable plain text."""
    text = re.sub(r"```.*?```", " ", markdown or "", flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^[#>\-\*\+]\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~]{1,3}([^*_~]+)[*_~]{1,3}", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def make_excerpt(markdown: str, *, length: int = 200) -> str:
    text = plain_text(markdown)
    if len(text) <= length:
        return text
    cut = text[:length].rsplit(" ", 1)[0].rstrip(",;:.")
    return f"{cut}…"


def reading_time_minutes(markdown: str) -> int:
    words = len(plain_text(markdown).split())
    return max(1, round(words / 200))


def _safe_url(url: str) -> str | None:
    url = (url or "").strip()
    if not url or any(ch in url for ch in ('"', "'", "<", ">", " ", "\n")):
        return None
    if _SAFE_URL_RE.match(url):
        return url
    return None


def _inline(escaped: str) -> str:
    """Inline formatting on ALREADY-escaped text."""
    # Code spans first; protect their content from further formatting.
    codes: list[str] = []

    def stash(match: re.Match[str]) -> str:
        codes.append(f"<code>{match.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", stash, escaped)

    def image(match: re.Match[str]) -> str:
        alt, url = match.group(1), _safe_url(html.unescape(match.group(2)))
        if url is None:
            return alt
        return f'<img src="{html.escape(url, quote=True)}" alt="{alt}" loading="lazy">'

    def link(match: re.Match[str]) -> str:
        label, url = match.group(1), _safe_url(html.unescape(match.group(2)))
        if url is None:
            return label
        return f'<a href="{html.escape(url, quote=True)}">{label}</a>'

    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", image, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^_]+)__", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!_)_([^_\n]+)_(?!_)", r"<em>\1</em>", text)
    text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)
    for index, code in enumerate(codes):
        text = text.replace(f"\x00{index}\x00", code)
    return text


def render_markdown(markdown: str) -> str:
    """Render the supported Markdown subset to safe HTML.

    Supported: #..###### headings, paragraphs, **bold**, *italic*,
    ~~strike~~, `code`, ``` fenced code, > blockquote, - / * bullet
    lists, 1. numbered lists, --- rules, [links](url), ![images](url).
    Raw HTML is escaped, never emitted.
    """
    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    list_tag: str | None = None
    in_code = False
    code_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline(html.escape(' '.join(paragraph)))}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    for raw in lines:
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
                code_lines = []
                in_code = False
            else:
                flush_paragraph()
                close_list()
                in_code = True
            continue
        if in_code:
            code_lines.append(raw)
            continue
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            close_list()
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(html.escape(heading.group(2)))}</h{level}>")
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush_paragraph()
            close_list()
            out.append("<hr>")
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            close_list()
            quoted = _inline(html.escape(stripped.lstrip("> ").strip()))
            out.append(f"<blockquote><p>{quoted}</p></blockquote>")
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        numbered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if bullet or numbered:
            flush_paragraph()
            wanted = "ul" if bullet else "ol"
            if list_tag != wanted:
                close_list()
                out.append(f"<{wanted}>")
                list_tag = wanted
            item = (bullet or numbered).group(1)  # type: ignore[union-attr]
            out.append(f"<li>{_inline(html.escape(item))}</li>")
            continue
        close_list()
        paragraph.append(stripped)

    if in_code:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
    flush_paragraph()
    close_list()
    return "\n".join(out)
