# SEO (`spanstack-seo`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

Sitemaps, robots.txt, meta tags, JSON-LD and an SEO audit for Spanstack.
Stdlib-only, no network, no HTML fetching/parsing — builders take plain
values and every emitted value is escaped for its context (XML text, HTML
attribute, or JSON inside a script tag).

```python
from spanstack_seo import (
    SitemapUrl,
    build_sitemap_files,
    RobotsRule,
    build_robots,
    meta_tags,
    open_graph,
    twitter_card,
    website,
    render_json_ld,
    Page,
    audit_pages,
)

files = build_sitemap_files(
    [
        SitemapUrl("https://example.com/", changefreq="daily", priority=1.0),
        SitemapUrl("https://example.com/about", lastmod="2026-12-01"),
    ],
    base_url="https://example.com",
)  # {"sitemap.xml": ...}; splits into index + sitemap-N.xml past max_urls

robots = build_robots(
    [RobotsRule(disallow=("/admin/", "/search"))],
    sitemaps=["https://example.com/sitemap.xml"],
)

head = "\n".join(
    [
        meta_tags(
            title="About — Example",
            description="…",
            canonical="https://example.com/about",
            hreflang={
                "en": "https://example.com/about",
                "ps": "https://example.com/ps/about",
                "x-default": "https://example.com/about",
            },
        ),
        open_graph(
            title="About — Example",
            url="https://example.com/about",
            image="https://example.com/og.png",
        ),
        twitter_card(title="About — Example"),
        render_json_ld(
            website(
                name="Example",
                url="https://example.com",
                search_url_template="https://example.com/search?q={search_term_string}",
            )
        ),
    ]
)

report = audit_pages([Page(url="https://example.com/", title="Home")])
report.issues  # [SeoIssue(code="title-too-short", severity=WARNING, ...), ...]
```

- **Sitemap**: `SitemapUrl(loc, lastmod, changefreq, priority)` validates
  absolute http(s) loc, changefreq vocabulary, priority 0.0–1.0.
  `build_sitemap` enforces the 50,000-URL protocol limit;
  `build_sitemap_files(urls, base_url, max_urls=50_000)` returns one
  `sitemap.xml`, or `sitemap-index.xml` + `sitemap-1.xml`… when splitting.
  `build_sitemap_index` builds an index from explicit refs.
- **robots.txt**: `RobotsRule(user_agent="*", allow=(), disallow=(),
  crawl_delay=None)` groups plus `Sitemap:` lines. Paths must start with
  `/` or `*`; newlines are rejected (no directive injection). No rules =
  allow-all.
- **Meta**: `meta_tags` (charset/viewport/title/description/keywords/
  author/robots/canonical/hreflang alternates), `open_graph` (`og:*`,
  absolute url/image enforced), `twitter_card` (card type validated).
- **JSON-LD**: `article`, `breadcrumb_list`, `organization`, `website`
  (with `SearchAction` when a `{search_term_string}` template is given),
  `faq_page`, `product` (single Offer + aggregate rating) return dicts;
  `render_json_ld` emits the script tag with `<`/`>`/`&` unicode-escaped,
  so a value containing `</script>` cannot break out.
- **Audit**: `audit_pages(pages, AuditConfig(...))` over caller-supplied
  `Page(url, title, description, canonical, h1s, images)` facts. Checks:
  missing/short/long title (30–60) and description (70–160), missing or
  non-absolute canonical, missing/multiple H1, missing/empty image alt
  (decorative images exempt), duplicate titles/descriptions across the
  set. Issues carry a stable `code`, `Severity` (error/warning/info),
  message and page URL; `AuditReport` offers `.errors`, `.warnings`,
  `.ok`, `.by_code()`.
