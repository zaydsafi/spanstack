"""Spanstack SEO: sitemaps, robots.txt, meta tags, JSON-LD, audit."""

from .audit import (
    AuditConfig,
    AuditReport,
    Page,
    PageImage,
    SeoIssue,
    Severity,
    audit_page,
    audit_pages,
)
from .errors import InvalidSeoError, SeoError
from .jsonld import (
    JsonLd,
    article,
    breadcrumb_list,
    faq_page,
    organization,
    product,
    render_json_ld,
    website,
)
from .meta import meta_tags, open_graph, title_tag, twitter_card
from .robots import RobotsRule, build_robots
from .sitemap import (
    MAX_URLS_PER_SITEMAP,
    SitemapRef,
    SitemapUrl,
    build_sitemap,
    build_sitemap_files,
    build_sitemap_index,
)

__version__ = "0.22.0-alpha"

__all__ = [
    "MAX_URLS_PER_SITEMAP",
    "AuditConfig",
    "AuditReport",
    "InvalidSeoError",
    "JsonLd",
    "Page",
    "PageImage",
    "RobotsRule",
    "SeoError",
    "SeoIssue",
    "Severity",
    "SitemapRef",
    "SitemapUrl",
    "__version__",
    "article",
    "audit_page",
    "audit_pages",
    "breadcrumb_list",
    "build_robots",
    "build_sitemap",
    "build_sitemap_files",
    "build_sitemap_index",
    "faq_page",
    "meta_tags",
    "open_graph",
    "organization",
    "product",
    "render_json_ld",
    "title_tag",
    "twitter_card",
    "website",
]
