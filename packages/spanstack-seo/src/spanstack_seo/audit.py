"""SEO audit checks over a set of pages.

Pure functions over caller-supplied page data (this package does not fetch
or parse HTML). Each finding is a :class:`SeoIssue` with a stable ``code``
and a :class:`Severity`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from urllib.parse import urlsplit


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class SeoIssue:
    code: str
    severity: Severity
    message: str
    url: str


@dataclass(frozen=True)
class PageImage:
    src: str = ""
    alt: str | None = None  # None = attribute missing; "" = decorative
    decorative: bool = False


@dataclass(frozen=True)
class Page:
    """The auditable facts about one page."""

    url: str
    title: str | None = None
    description: str | None = None
    canonical: str | None = None
    h1s: Sequence[str] = ()
    images: Sequence[PageImage] = ()


@dataclass(frozen=True)
class AuditConfig:
    title_min: int = 30
    title_max: int = 60
    description_min: int = 70
    description_max: int = 160
    require_canonical: bool = True


@dataclass
class AuditReport:
    issues: list[SeoIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[SeoIssue]:
        return [i for i in self.issues if i.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[SeoIssue]:
        return [i for i in self.issues if i.severity is Severity.WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors

    def by_code(self, code: str) -> list[SeoIssue]:
        return [i for i in self.issues if i.code == code]


def _is_absolute(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def audit_page(page: Page, config: AuditConfig | None = None) -> list[SeoIssue]:
    """Per-page checks (everything except cross-page duplicates)."""
    cfg = config or AuditConfig()
    issues: list[SeoIssue] = []

    def add(code: str, severity: Severity, message: str) -> None:
        issues.append(SeoIssue(code=code, severity=severity, message=message, url=page.url))

    title = (page.title or "").strip()
    if not title:
        add("missing-title", Severity.ERROR, "page has no <title>")
    elif len(title) < cfg.title_min:
        add(
            "title-too-short",
            Severity.WARNING,
            f"title is {len(title)} chars (recommended >= {cfg.title_min})",
        )
    elif len(title) > cfg.title_max:
        add(
            "title-too-long",
            Severity.WARNING,
            f"title is {len(title)} chars (recommended <= {cfg.title_max}); "
            "search engines may truncate it",
        )

    description = (page.description or "").strip()
    if not description:
        add("missing-description", Severity.WARNING, "page has no meta description")
    elif len(description) < cfg.description_min:
        add(
            "description-too-short",
            Severity.WARNING,
            f"description is {len(description)} chars (recommended >= {cfg.description_min})",
        )
    elif len(description) > cfg.description_max:
        add(
            "description-too-long",
            Severity.WARNING,
            f"description is {len(description)} chars "
            f"(recommended <= {cfg.description_max}); search engines may truncate it",
        )

    if not page.canonical:
        if cfg.require_canonical:
            add("missing-canonical", Severity.WARNING, "page has no canonical URL")
    elif not _is_absolute(page.canonical):
        add(
            "canonical-not-absolute",
            Severity.ERROR,
            f"canonical URL is not absolute: {page.canonical!r}",
        )

    h1s = [h for h in page.h1s if h and h.strip()]
    if not h1s:
        add("missing-h1", Severity.WARNING, "page has no <h1>")
    elif len(h1s) > 1:
        add("multiple-h1", Severity.WARNING, f"page has {len(h1s)} <h1> elements")

    for image in page.images:
        if image.decorative:
            continue
        if image.alt is None:
            add(
                "missing-alt",
                Severity.WARNING,
                f"image {image.src or '(no src)'} has no alt attribute",
            )
        elif not image.alt.strip():
            add(
                "empty-alt",
                Severity.INFO,
                f"image {image.src or '(no src)'} has empty alt text "
                "(mark decorative=True if intentional)",
            )
    return issues


def audit_pages(pages: Sequence[Page], config: AuditConfig | None = None) -> AuditReport:
    """Audit a page set: per-page checks plus duplicate title/description."""
    cfg = config or AuditConfig()
    issues: list[SeoIssue] = []
    for page in pages:
        issues.extend(audit_page(page, cfg))

    def duplicates(values: list[tuple[str, str]], code: str, label: str) -> None:
        seen: dict[str, str] = {}
        for url, value in values:
            normalized = " ".join(value.split()).casefold()
            if not normalized:
                continue
            if normalized in seen:
                issues.append(
                    SeoIssue(
                        code=code,
                        severity=Severity.WARNING,
                        message=f"{label} duplicates {seen[normalized]}: {value.strip()!r}",
                        url=url,
                    )
                )
            else:
                seen[normalized] = url

    duplicates([(p.url, p.title or "") for p in pages], "duplicate-title", "title")
    duplicates(
        [(p.url, p.description or "") for p in pages],
        "duplicate-description",
        "description",
    )
    return AuditReport(issues=issues)
