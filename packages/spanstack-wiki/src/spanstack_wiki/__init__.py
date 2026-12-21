"""Spanstack Wiki: pages, safe markdown, revisions, backlinks, search."""

from .errors import (
    DuplicatePageError,
    InvalidPageError,
    PageNotFoundError,
    PermissionDeniedError,
    RevisionNotFoundError,
    WikiError,
)
from .markdown import TocEntry, extract_toc, extract_wikilinks, render_markdown, slugify
from .wiki import Page, PageRevision, Role, SearchResult, Wiki

__version__ = "0.22.0-alpha"

__all__ = [
    "DuplicatePageError",
    "InvalidPageError",
    "Page",
    "PageNotFoundError",
    "PageRevision",
    "PermissionDeniedError",
    "RevisionNotFoundError",
    "Role",
    "SearchResult",
    "TocEntry",
    "Wiki",
    "WikiError",
    "__version__",
    "extract_toc",
    "extract_wikilinks",
    "render_markdown",
    "slugify",
]
