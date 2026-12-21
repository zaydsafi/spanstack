"""JSON-LD structured-data builders (schema.org subsets).

Builders return plain ``dict``\\ s; :func:`render_json_ld` serializes one
into a ``<script type="application/ld+json">`` tag with ``<``, ``>`` and
``&`` unicode-escaped so embedded values can never break out of the tag.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ._util import require_absolute_url, require_text
from .errors import InvalidSeoError

JsonLd = dict[str, Any]
_CONTEXT = "https://schema.org"


def _iso(value: date | datetime | str) -> str:
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def _person(name: str | Mapping[str, Any]) -> Any:
    if isinstance(name, Mapping):
        return dict(name)
    return {"@type": "Person", "name": require_text(name, "person name")}


def article(
    *,
    headline: str,
    url: str | None = None,
    description: str | None = None,
    image: str | Sequence[str] | None = None,
    author: str | Mapping[str, Any] | Sequence[str | Mapping[str, Any]] | None = None,
    publisher: str | Mapping[str, Any] | None = None,
    date_published: date | datetime | str | None = None,
    date_modified: date | datetime | str | None = None,
) -> JsonLd:
    data: JsonLd = {
        "@context": _CONTEXT,
        "@type": "Article",
        "headline": require_text(headline, "headline"),
    }
    if url is not None:
        data["url"] = require_absolute_url(url, "article url")
        data["mainEntityOfPage"] = {"@type": "WebPage", "@id": data["url"]}
    if description:
        data["description"] = description
    if image:
        images = [image] if isinstance(image, str) else list(image)
        data["image"] = [require_absolute_url(i, "article image") for i in images]
    if author is not None:
        if isinstance(author, (str, Mapping)):
            data["author"] = _person(author)
        else:
            data["author"] = [_person(a) for a in author]
    if publisher is not None:
        data["publisher"] = (
            dict(publisher)
            if isinstance(publisher, Mapping)
            else {"@type": "Organization", "name": require_text(publisher, "publisher")}
        )
    if date_published is not None:
        data["datePublished"] = _iso(date_published)
    if date_modified is not None:
        data["dateModified"] = _iso(date_modified)
    return data


def breadcrumb_list(items: Sequence[tuple[str, str | None]]) -> JsonLd:
    """``items``: (name, absolute-url-or-None) pairs, root first."""
    if not items:
        raise InvalidSeoError("breadcrumb_list needs at least one item")
    elements = []
    for position, (name, url) in enumerate(items, start=1):
        element: JsonLd = {
            "@type": "ListItem",
            "position": position,
            "name": require_text(name, "breadcrumb name"),
        }
        if url is not None:
            element["item"] = require_absolute_url(url, "breadcrumb url")
        elements.append(element)
    return {"@context": _CONTEXT, "@type": "BreadcrumbList", "itemListElement": elements}


def organization(
    *,
    name: str,
    url: str | None = None,
    logo: str | None = None,
    description: str | None = None,
    same_as: Sequence[str] = (),
) -> JsonLd:
    data: JsonLd = {
        "@context": _CONTEXT,
        "@type": "Organization",
        "name": require_text(name, "organization name"),
    }
    if url is not None:
        data["url"] = require_absolute_url(url, "organization url")
    if logo is not None:
        data["logo"] = require_absolute_url(logo, "organization logo")
    if description:
        data["description"] = description
    if same_as:
        data["sameAs"] = [require_absolute_url(u, "sameAs url") for u in same_as]
    return data


def website(
    *,
    name: str,
    url: str,
    search_url_template: str | None = None,
    description: str | None = None,
) -> JsonLd:
    """WebSite, optionally with a SearchAction (``{search_term_string}``)."""
    data: JsonLd = {
        "@context": _CONTEXT,
        "@type": "WebSite",
        "name": require_text(name, "website name"),
        "url": require_absolute_url(url, "website url"),
    }
    if description:
        data["description"] = description
    if search_url_template is not None:
        if "{search_term_string}" not in search_url_template:
            raise InvalidSeoError(
                "search_url_template must contain {search_term_string}, "
                f"got {search_url_template!r}"
            )
        data["potentialAction"] = {
            "@type": "SearchAction",
            "target": {
                "@type": "EntryPoint",
                "urlTemplate": search_url_template,
            },
            "query-input": "required name=search_term_string",
        }
    return data


def faq_page(questions: Sequence[tuple[str, str]]) -> JsonLd:
    """FAQPage from (question, answer) pairs."""
    if not questions:
        raise InvalidSeoError("faq_page needs at least one question")
    return {
        "@context": _CONTEXT,
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": require_text(question, "FAQ question"),
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": require_text(answer, "FAQ answer"),
                },
            }
            for question, answer in questions
        ],
    }


def product(
    *,
    name: str,
    description: str | None = None,
    image: str | Sequence[str] | None = None,
    sku: str | None = None,
    brand: str | None = None,
    price: Decimal | int | str | None = None,
    price_currency: str | None = None,
    availability: str | None = None,
    url: str | None = None,
    rating_value: float | None = None,
    review_count: int | None = None,
) -> JsonLd:
    """Product subset with a single Offer and optional aggregate rating."""
    data: JsonLd = {
        "@context": _CONTEXT,
        "@type": "Product",
        "name": require_text(name, "product name"),
    }
    if description:
        data["description"] = description
    if image:
        images = [image] if isinstance(image, str) else list(image)
        data["image"] = [require_absolute_url(i, "product image") for i in images]
    if sku:
        data["sku"] = sku
    if brand:
        data["brand"] = {"@type": "Brand", "name": require_text(brand, "brand")}
    if price is not None:
        if not price_currency or len(price_currency) != 3:
            raise InvalidSeoError("price_currency (3-letter code) is required with price")
        offer: JsonLd = {
            "@type": "Offer",
            "price": format(Decimal(str(price)), "f"),
            "priceCurrency": price_currency.upper(),
        }
        if url is not None:
            offer["url"] = require_absolute_url(url, "offer url")
        if availability:
            offer["availability"] = (
                availability
                if availability.startswith("http")
                else f"https://schema.org/{availability}"
            )
        data["offers"] = offer
    elif url is not None:
        data["url"] = require_absolute_url(url, "product url")
    if rating_value is not None:
        if not 0 <= rating_value <= 5:
            raise InvalidSeoError(f"rating_value must be 0..5, got {rating_value}")
        rating: JsonLd = {"@type": "AggregateRating", "ratingValue": rating_value}
        if review_count is not None:
            if review_count < 0:
                raise InvalidSeoError(f"review_count must be >= 0, got {review_count}")
            rating["reviewCount"] = review_count
        data["aggregateRating"] = rating
    return data


def render_json_ld(data: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> str:
    """Serialize to a script tag; ``</script>`` in values cannot break out."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{payload}</script>'
