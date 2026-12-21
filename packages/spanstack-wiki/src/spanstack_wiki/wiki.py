"""In-memory wiki: pages, revisions, backlinks, search, permissions.

Storage is process-local dicts only: no persistence, no network, no auth
system. Callers supply the actor's :class:`Role`; mapping real users to
roles is the host application's job.

Revisions: every create/update/restore appends an immutable snapshot to the
page's own history (diff/restore work from those). Optionally, a duck-typed
external revision store may be injected: any object with a ``record``
method is called as ``record("wiki_page", slug, {"title": ..., "body":
...}, actor=actor)`` (falling back to a positional actor if the signature
rejects the keyword). This matches ``spanstack_revisions.Revisions.record``
without depending on it. Hook errors propagate; the snapshot is stored
first, so history is never lost because the hook failed.
"""

from __future__ import annotations

import difflib
import inspect
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from .errors import (
    DuplicatePageError,
    InvalidPageError,
    PageNotFoundError,
    PermissionDeniedError,
    RevisionNotFoundError,
)
from .markdown import (
    TocEntry,
    extract_toc,
    extract_wikilinks,
    render_markdown,
    slugify,
    validate_slug,
)


class Role(Enum):
    """Wiki roles, weakest to strongest."""

    VIEWER = "viewer"
    EDITOR = "editor"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        return {"viewer": 1, "editor": 2, "admin": 3}[self.value]

    def at_least(self, other: Role) -> bool:
        return self.rank >= other.rank

    @classmethod
    def coerce(cls, value: Role | str) -> Role:
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().lower())
        except ValueError:
            raise InvalidPageError(f"unknown role: {value!r}") from None


@dataclass(frozen=True)
class Page:
    """A wiki page. Immutable snapshot; edits replace the stored page."""

    slug: str
    title: str
    body: str
    locked: bool = False
    protected: bool = False
    created_by: str = ""
    updated_by: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None
    revision: int = 1

    def to_dict(self) -> dict:
        return {
            "slug": self.slug,
            "title": self.title,
            "body": self.body,
            "locked": self.locked,
            "protected": self.protected,
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "revision": self.revision,
        }


@dataclass(frozen=True)
class PageRevision:
    """One immutable snapshot in a page's history."""

    number: int
    slug: str
    title: str
    body: str
    actor: str
    action: str  # "create" | "update" | "restore"
    created_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "slug": self.slug,
            "title": self.title,
            "body": self.body,
            "actor": self.actor,
            "action": self.action,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


@dataclass(frozen=True)
class SearchResult:
    slug: str
    title: str
    score: int
    snippet: str

    def to_dict(self) -> dict:
        return {
            "slug": self.slug,
            "title": self.title,
            "score": self.score,
            "snippet": self.snippet,
        }


def _require(role: Role | str, minimum: Role, action: str) -> Role:
    coerced = Role.coerce(role)
    if not coerced.at_least(minimum):
        raise PermissionDeniedError(
            f"role {coerced.value!r} cannot {action}; requires {minimum.value!r}"
        )
    return coerced


def _clean_title(title: str) -> str:
    if not isinstance(title, str) or not title.strip():
        raise InvalidPageError("page title must be a non-empty string")
    return title.strip()


def _clean_body(body: str) -> str:
    if not isinstance(body, str):
        raise InvalidPageError("page body must be a string")
    return body


@dataclass
class Wiki:
    """A collection of pages with history, backlinks and search."""

    revision_store: Any = None
    _pages: dict[str, Page] = field(default_factory=dict, init=False, repr=False)
    _history: dict[str, list[PageRevision]] = field(default_factory=dict, init=False, repr=False)
    _backlinks: dict[str, list[str]] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    # -- internal helpers -------------------------------------------------
    def _now(self, now: datetime | None) -> datetime:
        moment = now if now is not None else datetime.now(UTC)
        if moment.tzinfo is None:
            raise InvalidPageError("now must be timezone-aware")
        return moment

    def _get(self, slug: str) -> Page:
        page = self._pages.get(slug)
        if page is None:
            raise PageNotFoundError(slug)
        return page

    def _rebuild_backlinks(self) -> None:
        index: dict[str, list[str]] = {}
        for slug in sorted(self._pages):
            for target in extract_wikilinks(self._pages[slug].body):
                if target != slug:
                    index.setdefault(target, []).append(slug)
        self._backlinks = index

    def _snapshot(self, page: Page, actor: str, action: str, now: datetime) -> PageRevision:
        history = self._history.setdefault(page.slug, [])
        revision = PageRevision(
            number=len(history) + 1,
            slug=page.slug,
            title=page.title,
            body=page.body,
            actor=actor,
            action=action,
            created_at=now,
        )
        history.append(revision)
        self._notify_external(page, actor)
        return revision

    def _notify_external(self, page: Page, actor: str) -> None:
        store = self.revision_store
        record = getattr(store, "record", None)
        if store is None or not callable(record):
            return
        data = {"title": page.title, "body": page.body}
        try:
            params: Mapping[str, inspect.Parameter] = inspect.signature(record).parameters
        except (TypeError, ValueError):
            params = {}
        if "actor" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        ):
            record("wiki_page", page.slug, data, actor=actor)
        else:
            record("wiki_page", page.slug, data)

    def _check_editable(self, page: Page, role: Role) -> None:
        if page.locked:
            raise PermissionDeniedError(
                f"page {page.slug!r} is locked; an admin must unlock it before editing"
            )
        if page.protected and not role.at_least(Role.ADMIN):
            raise PermissionDeniedError(f"page {page.slug!r} is protected; only admins may edit it")

    # -- pages ------------------------------------------------------------
    def create_page(
        self,
        title: str,
        body: str = "",
        *,
        slug: str | None = None,
        actor: str = "",
        role: Role | str = Role.EDITOR,
        now: datetime | None = None,
    ) -> Page:
        _require(role, Role.EDITOR, "create pages")
        title = _clean_title(title)
        body = _clean_body(body)
        slug = validate_slug(slug) if slug is not None else slugify(title)
        moment = self._now(now)
        with self._lock:
            if slug in self._pages:
                raise DuplicatePageError(slug)
            page = Page(
                slug=slug,
                title=title,
                body=body,
                created_by=actor,
                updated_by=actor,
                created_at=moment,
                updated_at=moment,
                revision=1,
            )
            self._pages[slug] = page
            self._rebuild_backlinks()
            self._snapshot(page, actor, "create", moment)
            return page

    def get_page(self, slug: str, *, role: Role | str = Role.VIEWER) -> Page:
        _require(role, Role.VIEWER, "view pages")
        with self._lock:
            return self._get(slug)

    def list_pages(self, *, role: Role | str = Role.VIEWER) -> list[Page]:
        _require(role, Role.VIEWER, "view pages")
        with self._lock:
            return [self._pages[slug] for slug in sorted(self._pages)]

    def update_page(
        self,
        slug: str,
        *,
        title: str | None = None,
        body: str | None = None,
        actor: str = "",
        role: Role | str = Role.EDITOR,
        now: datetime | None = None,
    ) -> Page:
        coerced = _require(role, Role.EDITOR, "edit pages")
        if title is None and body is None:
            raise InvalidPageError("update_page needs a title and/or body")
        moment = self._now(now)
        with self._lock:
            page = self._get(slug)
            self._check_editable(page, coerced)
            updated = replace(
                page,
                title=_clean_title(title) if title is not None else page.title,
                body=_clean_body(body) if body is not None else page.body,
                updated_by=actor,
                updated_at=moment,
                revision=page.revision + 1,
            )
            self._pages[slug] = updated
            self._rebuild_backlinks()
            self._snapshot(updated, actor, "update", moment)
            return updated

    def delete_page(self, slug: str, *, actor: str = "", role: Role | str = Role.ADMIN) -> Page:
        _require(role, Role.ADMIN, "delete pages")
        with self._lock:
            page = self._get(slug)
            del self._pages[slug]
            self._history.pop(slug, None)
            self._rebuild_backlinks()
            return page

    # -- lock / protect ---------------------------------------------------
    def set_locked(
        self, slug: str, locked: bool, *, actor: str = "", role: Role | str = Role.ADMIN
    ) -> Page:
        """Lock (nobody edits, not even admins) or unlock. Admin only."""
        _require(role, Role.ADMIN, "lock/unlock pages")
        with self._lock:
            page = replace(self._get(slug), locked=bool(locked), updated_by=actor)
            self._pages[slug] = page
            return page

    def set_protected(
        self, slug: str, protected: bool, *, actor: str = "", role: Role | str = Role.ADMIN
    ) -> Page:
        """Protect (admin-only edits) or unprotect. Admin only."""
        _require(role, Role.ADMIN, "protect/unprotect pages")
        with self._lock:
            page = replace(self._get(slug), protected=bool(protected), updated_by=actor)
            self._pages[slug] = page
            return page

    # -- rendering / TOC / links ------------------------------------------
    def render_page(self, slug: str, *, role: Role | str = Role.VIEWER) -> str:
        page = self.get_page(slug, role=role)
        with self._lock:
            existing = set(self._pages)

        def resolver(target: str) -> str | None:
            from urllib.parse import quote

            return f"/wiki/{quote(target, safe='')}" if target in existing else None

        return render_markdown(page.body, link_resolver=resolver)

    def toc(self, slug: str, *, role: Role | str = Role.VIEWER) -> list[TocEntry]:
        return extract_toc(self.get_page(slug, role=role).body)

    def outgoing_links(self, slug: str, *, role: Role | str = Role.VIEWER) -> list[str]:
        return extract_wikilinks(self.get_page(slug, role=role).body)

    def backlinks(self, slug: str, *, role: Role | str = Role.VIEWER) -> list[str]:
        """Slugs of pages linking to ``slug`` (target need not exist)."""
        _require(role, Role.VIEWER, "view pages")
        with self._lock:
            return list(self._backlinks.get(slug, []))

    def broken_links(self, *, role: Role | str = Role.VIEWER) -> dict[str, list[str]]:
        """Map source slug -> wikilink targets with no page."""
        _require(role, Role.VIEWER, "view pages")
        with self._lock:
            result: dict[str, list[str]] = {}
            for slug in sorted(self._pages):
                missing = [
                    t for t in extract_wikilinks(self._pages[slug].body) if t not in self._pages
                ]
                if missing:
                    result[slug] = missing
            return result

    # -- revisions ----------------------------------------------------------
    def history(self, slug: str, *, role: Role | str = Role.VIEWER) -> list[PageRevision]:
        _require(role, Role.VIEWER, "view page history")
        with self._lock:
            self._get(slug)
            return list(self._history.get(slug, []))

    def get_revision(
        self, slug: str, number: int, *, role: Role | str = Role.VIEWER
    ) -> PageRevision:
        for revision in self.history(slug, role=role):
            if revision.number == number:
                return revision
        raise RevisionNotFoundError(f"{slug}@{number}")

    def diff(
        self, slug: str, from_number: int, to_number: int, *, role: Role | str = Role.VIEWER
    ) -> str:
        """Unified diff of title+body between two revisions ('' if equal)."""
        old = self.get_revision(slug, from_number, role=role)
        new = self.get_revision(slug, to_number, role=role)
        old_lines = f"# {old.title}\n{old.body}".splitlines()
        new_lines = f"# {new.title}\n{new.body}".splitlines()
        return "\n".join(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"{slug}@{from_number}",
                tofile=f"{slug}@{to_number}",
                lineterm="",
            )
        )

    def restore(
        self,
        slug: str,
        number: int,
        *,
        actor: str = "",
        role: Role | str = Role.EDITOR,
        now: datetime | None = None,
    ) -> Page:
        """Restore title/body from a revision as a *new* revision."""
        coerced = _require(role, Role.EDITOR, "restore pages")
        moment = self._now(now)
        with self._lock:
            page = self._get(slug)
            self._check_editable(page, coerced)
            revision = self.get_revision(slug, number, role=coerced)
            restored = replace(
                page,
                title=revision.title,
                body=revision.body,
                updated_by=actor,
                updated_at=moment,
                revision=page.revision + 1,
            )
            self._pages[slug] = restored
            self._rebuild_backlinks()
            self._snapshot(restored, actor, "restore", moment)
            return restored

    # -- search -------------------------------------------------------------
    def search(
        self, query: str, *, role: Role | str = Role.VIEWER, limit: int = 20
    ) -> list[SearchResult]:
        """Full-text search over title/body.

        Ranking: each query term scores 5 per title occurrence and 1 per
        body occurrence (whole-word, case-insensitive, Unicode-aware); an
        exact phrase match adds 10 (title) / 3 (body). Ties break by slug.
        This is a linear scan, not an inverted index.
        """
        _require(role, Role.VIEWER, "search pages")
        if not isinstance(query, str) or limit < 1:
            raise InvalidPageError("query must be a string and limit >= 1")
        terms = re.findall(r"\w+", query.lower(), flags=re.UNICODE)
        if not terms:
            return []
        phrase = query.strip().lower()
        results: list[SearchResult] = []
        with self._lock:
            pages = list(self._pages.values())
        for page in pages:
            title_words = re.findall(r"\w+", page.title.lower(), flags=re.UNICODE)
            body_words = re.findall(r"\w+", page.body.lower(), flags=re.UNICODE)
            score = sum(5 * title_words.count(t) + body_words.count(t) for t in terms)
            if len(terms) > 1:
                if phrase in page.title.lower():
                    score += 10
                if phrase in page.body.lower():
                    score += 3
            if score == 0:
                continue
            results.append(
                SearchResult(
                    slug=page.slug,
                    title=page.title,
                    score=score,
                    snippet=_snippet(page.body, terms),
                )
            )
        results.sort(key=lambda r: (-r.score, r.slug))
        return results[:limit]


def _snippet(body: str, terms: list[str], width: int = 120) -> str:
    flat = " ".join(body.split())
    lowered = flat.lower()
    positions = [lowered.find(term) for term in terms if lowered.find(term) >= 0]
    if not positions:
        return flat[:width]
    start = max(0, min(positions) - 40)
    snippet = flat[start : start + width]
    prefix = "…" if start > 0 else ""
    suffix = "…" if start + width < len(flat) else ""
    return f"{prefix}{snippet}{suffix}"
