# spanstack-seo: sitemap, robots, meta/OG/Twitter, JSON-LD, audit.
import json
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from spanstack_seo import (
    AuditConfig,
    InvalidSeoError,
    Page,
    PageImage,
    RobotsRule,
    Severity,
    SitemapRef,
    SitemapUrl,
    article,
    audit_page,
    audit_pages,
    breadcrumb_list,
    build_robots,
    build_sitemap,
    build_sitemap_files,
    build_sitemap_index,
    faq_page,
    meta_tags,
    open_graph,
    organization,
    product,
    render_json_ld,
    title_tag,
    twitter_card,
    website,
)

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def locs(xml_text):
    root = ET.fromstring(xml_text)
    return [el.text for el in root.findall(".//sm:loc", NS)]


# -- sitemap ------------------------------------------------------------------


def test_sitemap_basic_fields_and_xml_valid():
    xml_text = build_sitemap(
        [
            SitemapUrl(
                "https://example.com/", lastmod=date(2026, 12, 1), changefreq="daily", priority=1.0
            ),
            "https://example.com/about",
        ]
    )
    assert locs(xml_text) == ["https://example.com/", "https://example.com/about"]
    assert "<lastmod>2026-12-01</lastmod>" in xml_text
    assert "<changefreq>daily</changefreq>" in xml_text
    assert "<priority>1.0</priority>" in xml_text
    ET.fromstring(xml_text)  # well-formed


def test_sitemap_escapes_xml_in_loc():
    xml_text = build_sitemap(["https://example.com/search?a=1&b=2"])
    assert "a=1&amp;b=2" in xml_text
    assert locs(xml_text) == ["https://example.com/search?a=1&b=2"]
    with pytest.raises(InvalidSeoError):  # raw < > " in a URL are rejected
        SitemapUrl("https://example.com/search?b=<x>")


def test_sitemap_validation():
    with pytest.raises(InvalidSeoError):
        SitemapUrl("/relative/path")
    with pytest.raises(InvalidSeoError):
        SitemapUrl("https://example.com/", changefreq="sometimes")
    with pytest.raises(InvalidSeoError):
        SitemapUrl("https://example.com/", priority=1.5)
    with pytest.raises(InvalidSeoError):
        build_sitemap([SitemapUrl("https://example.com/", lastmod="not-a-date")])


def test_sitemap_lastmod_datetime_and_string():
    xml_text = build_sitemap(
        [
            SitemapUrl("https://example.com/a", lastmod=datetime(2026, 12, 1, 10, tzinfo=UTC)),
            SitemapUrl("https://example.com/b", lastmod="2026-11-30"),
        ]
    )
    assert "<lastmod>2026-12-01T10:00:00+00:00</lastmod>" in xml_text
    assert "<lastmod>2026-11-30</lastmod>" in xml_text


def test_sitemap_index():
    xml_text = build_sitemap_index(
        [
            SitemapRef("https://example.com/sitemap-1.xml", lastmod=date(2026, 12, 1)),
            "https://example.com/sitemap-2.xml",
        ]
    )
    assert "<sitemapindex" in xml_text
    assert locs(xml_text) == [
        "https://example.com/sitemap-1.xml",
        "https://example.com/sitemap-2.xml",
    ]


def test_sitemap_files_single_and_split():
    urls = [f"https://example.com/p{i}" for i in range(5)]
    single = build_sitemap_files(urls, "https://example.com")
    assert list(single) == ["sitemap.xml"]
    split = build_sitemap_files(urls, "https://example.com/", max_urls=2)
    assert list(split) == ["sitemap-index.xml", "sitemap-1.xml", "sitemap-2.xml", "sitemap-3.xml"]
    assert locs(split["sitemap-index.xml"]) == [
        "https://example.com/sitemap-1.xml",
        "https://example.com/sitemap-2.xml",
        "https://example.com/sitemap-3.xml",
    ]
    assert locs(split["sitemap-3.xml"]) == ["https://example.com/p4"]
    with pytest.raises(InvalidSeoError):
        build_sitemap_files(urls, "https://example.com", max_urls=0)


# -- robots ---------------------------------------------------------------------


def test_robots_rules_and_sitemaps():
    text = build_robots(
        [
            RobotsRule(disallow=("/admin/", "/search"), allow=("/search/help",)),
            RobotsRule(user_agent="BadBot", disallow=("/",), crawl_delay=10),
        ],
        sitemaps=["https://example.com/sitemap.xml"],
    )
    assert "User-agent: *\nAllow: /search/help\nDisallow: /admin/" in text
    assert "User-agent: BadBot\nDisallow: /\nCrawl-delay: 10" in text
    assert text.endswith("Sitemap: https://example.com/sitemap.xml\n")


def test_robots_default_allow_all_and_validation():
    assert build_robots() == "User-agent: *\nDisallow:\n"
    with pytest.raises(InvalidSeoError):
        RobotsRule(disallow=("admin",))  # must start with /
    with pytest.raises(InvalidSeoError):
        RobotsRule(disallow=("/x\nDisallow: /y",))  # directive injection
    with pytest.raises(InvalidSeoError):
        build_robots(sitemaps=["/sitemap.xml"])


# -- meta / OG / Twitter ----------------------------------------------------------


def test_meta_tags_full_block():
    html = meta_tags(
        title="About — Example",
        description="All about Example.",
        canonical="https://example.com/about",
        robots="index,follow",
        hreflang={
            "en": "https://example.com/about",
            "ps": "https://example.com/ps/about",
            "x-default": "https://example.com/about",
        },
    )
    assert '<meta charset="utf-8">' in html
    assert "<title>About — Example</title>" in html
    assert '<meta name="description" content="All about Example.">' in html
    assert '<link rel="canonical" href="https://example.com/about">' in html
    assert 'hreflang="ps" href="https://example.com/ps/about"' in html
    assert 'hreflang="x-default"' in html


def test_meta_escaping_xss():
    payload = '"><script>alert(1)</script>'
    html = meta_tags(title=payload, description=payload, charset=None, viewport=None)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html and "&quot;" in html
    assert title_tag("a & b <c>") == "<title>a &amp; b &lt;c&gt;</title>"


def test_meta_validation():
    with pytest.raises(InvalidSeoError):
        meta_tags(canonical="/about")
    with pytest.raises(InvalidSeoError):
        meta_tags(hreflang={"en us": "https://example.com/"})
    with pytest.raises(InvalidSeoError):
        meta_tags(title="   ")


def test_open_graph_and_twitter():
    og = open_graph(
        title="Post",
        type="article",
        url="https://example.com/post",
        description="Desc",
        image="https://example.com/og.png",
        image_alt="Cover",
        site_name="Example",
        locale="ps_AF",
    )
    assert '<meta property="og:type" content="article">' in og
    assert '<meta property="og:image" content="https://example.com/og.png">' in og
    assert '<meta property="og:image:alt" content="Cover">' in og
    tw = twitter_card(title="Post", site="@example")
    assert '<meta name="twitter:card" content="summary_large_image">' in tw
    assert '<meta name="twitter:site" content="@example">' in tw
    with pytest.raises(InvalidSeoError):
        open_graph(title="x", image="/relative.png")
    with pytest.raises(InvalidSeoError):
        twitter_card(card="huge")


# -- JSON-LD -----------------------------------------------------------------------


def test_jsonld_article():
    data = article(
        headline="Hello",
        url="https://example.com/hello",
        author="Salahuddin",
        publisher="Hasas Tech",
        date_published=date(2026, 12, 21),
        image="https://example.com/i.png",
    )
    assert data["@type"] == "Article" and data["@context"] == "https://schema.org"
    assert data["author"] == {"@type": "Person", "name": "Salahuddin"}
    assert data["publisher"]["@type"] == "Organization"
    assert data["datePublished"] == "2026-12-21"
    assert data["mainEntityOfPage"]["@id"] == "https://example.com/hello"


def test_jsonld_breadcrumb_org_website_faq():
    crumbs = breadcrumb_list(
        [
            ("Home", "https://example.com/"),
            ("Blog", "https://example.com/blog"),
            ("Post", None),
        ]
    )
    assert [e["position"] for e in crumbs["itemListElement"]] == [1, 2, 3]
    assert "item" not in crumbs["itemListElement"][2]
    org = organization(
        name="Hasas Tech", url="https://example.com", same_as=["https://github.com/example"]
    )
    assert org["sameAs"] == ["https://github.com/example"]
    site = website(
        name="Example",
        url="https://example.com",
        search_url_template="https://example.com/search?q={search_term_string}",
    )
    action = site["potentialAction"]
    assert action["@type"] == "SearchAction"
    assert action["query-input"] == "required name=search_term_string"
    faq = faq_page([("What?", "This.")])
    assert faq["mainEntity"][0]["acceptedAnswer"]["text"] == "This."
    with pytest.raises(InvalidSeoError):
        website(
            name="x", url="https://example.com", search_url_template="https://example.com/search"
        )
    with pytest.raises(InvalidSeoError):
        faq_page([])


def test_jsonld_product():
    data = product(
        name="Widget",
        brand="Acme",
        sku="W-1",
        price=Decimal("19.99"),
        price_currency="usd",
        availability="InStock",
        url="https://example.com/widget",
        rating_value=4.5,
        review_count=12,
    )
    assert data["offers"]["price"] == "19.99"
    assert data["offers"]["priceCurrency"] == "USD"
    assert data["offers"]["availability"] == "https://schema.org/InStock"
    assert data["aggregateRating"] == {
        "@type": "AggregateRating",
        "ratingValue": 4.5,
        "reviewCount": 12,
    }
    with pytest.raises(InvalidSeoError):
        product(name="x", price="10")  # currency required
    with pytest.raises(InvalidSeoError):
        product(name="x", rating_value=6)


def test_render_json_ld_escapes_script_breakout():
    data = faq_page([("Q", "</script><script>alert(1)</script>")])
    html = render_json_ld(data)
    assert html.startswith('<script type="application/ld+json">')
    assert html.count("</script>") == 1  # only the real closing tag
    payload = html.removeprefix('<script type="application/ld+json">').removesuffix("</script>")
    assert json.loads(payload)["mainEntity"][0]["acceptedAnswer"]["text"].startswith("</script>")


# -- audit ---------------------------------------------------------------------------


def good_page(url="https://example.com/", **overrides):
    fields = {
        "url": url,
        "title": "A perfectly reasonable page title here",
        "description": "A meta description that is long enough to be useful "
        "for search results and readers alike, truly.",
        "canonical": url,
        "h1s": ["Welcome"],
        "images": [PageImage(src="/hero.png", alt="Hero image")],
    }
    fields.update(overrides)
    return Page(**fields)


def codes(issues):
    return [issue.code for issue in issues]


def test_audit_clean_page_has_no_issues():
    report = audit_pages([good_page()])
    assert report.issues == [] and report.ok


def test_audit_missing_and_length_checks():
    page = Page(url="https://example.com/x", title="Short", description="x" * 200)
    found = codes(audit_page(page))
    assert "title-too-short" in found
    assert "description-too-long" in found
    assert "missing-canonical" in found
    assert "missing-h1" in found
    empty = audit_page(Page(url="https://example.com/y"))
    assert "missing-title" in codes(empty)
    assert "missing-description" in codes(empty)
    missing_title = next(i for i in empty if i.code == "missing-title")
    assert missing_title.severity is Severity.ERROR
    long_title = audit_page(good_page(title="t" * 80))
    assert "title-too-long" in codes(long_title)


def test_audit_canonical_h1_alt_checks():
    page = good_page(
        canonical="/relative",
        h1s=["One", "Two"],
        images=[
            PageImage(src="/a.png"),  # missing alt
            PageImage(src="/b.png", alt=""),  # empty alt
            PageImage(src="/c.png", alt="", decorative=True),  # exempt
            PageImage(src="/d.png", alt="Fine"),
        ],
    )
    issues = audit_page(page)
    assert codes(issues).count("missing-alt") == 1
    assert codes(issues).count("empty-alt") == 1
    assert "canonical-not-absolute" in codes(issues)
    assert "multiple-h1" in codes(issues)
    canonical_issue = next(i for i in issues if i.code == "canonical-not-absolute")
    assert canonical_issue.severity is Severity.ERROR


def test_audit_duplicate_titles_and_descriptions():
    pages = [
        good_page("https://example.com/a"),
        good_page("https://example.com/b"),  # same title + description
        good_page(
            "https://example.com/c",
            title="Another distinct title for page c",
            description="A different description that is also long enough "
            "to pass the length checks in the audit config.",
        ),
    ]
    report = audit_pages(pages)
    assert len(report.by_code("duplicate-title")) == 1
    assert report.by_code("duplicate-title")[0].url == "https://example.com/b"
    assert len(report.by_code("duplicate-description")) == 1
    assert report.ok  # warnings only


def test_audit_config_thresholds():
    page = good_page(title="Short but ok here")
    assert "title-too-short" in codes(audit_page(page))
    relaxed = AuditConfig(title_min=10, require_canonical=False)
    assert "title-too-short" not in codes(audit_page(page, relaxed))
    no_canonical = good_page(canonical=None)
    assert "missing-canonical" not in codes(audit_page(no_canonical, relaxed))
