# Compatibility matrix + upgrade checker (Milestone 12).
#
# Statuses are grounded in docs/feature-status.md and subsystem docs --
# TESTED means tests ran here, TESTED-MOCK means mock transport only,
# TEMPLATE-ONLY / STRUCTURAL means generated files were asserted but
# never built/applied, SUBSET is a partial implementation, PLANNED is
# not implemented. Nothing here upgrades a status beyond its evidence.
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

__all__ = [
    "COMPATIBILITY_MATRIX",
    "DEPRECATION_POLICY",
    "SEMVER_POLICY",
    "STATUSES",
    "compatibility_matrix",
    "parse_changelog",
    "render_compatibility_markdown",
    "upgrade_check",
]

STATUSES = ("TESTED", "TESTED-MOCK", "TEMPLATE-ONLY", "SUBSET", "STRUCTURAL", "PLANNED")


def _row(category: str, item: str, status: str, evidence: str, notes: str = "") -> dict[str, str]:
    assert status in STATUSES, status
    return {
        "category": category,
        "item": item,
        "status": status,
        "evidence": evidence,
        "notes": notes,
    }


COMPATIBILITY_MATRIX: list[dict[str, str]] = [
    # Python / OS: pyproject requires-python >=3.11 everywhere; the test
    # suite in this repo ran on CPython 3.13 (Linux VM). Other versions /
    # OSes have no CI evidence (CI workflows written, unproven).
    _row(
        "Python",
        "CPython 3.13 (Linux)",
        "TESTED",
        "full pytest suite in this repo's venv (3.13)",
        "the only interpreter with recorded test runs",
    ),
    _row(
        "Python",
        "CPython 3.11 / 3.12",
        "STRUCTURAL",
        "requires-python >=3.11 in every package pyproject.toml",
        "declared floor; no recorded 3.11/3.12 test run, CI unproven",
    ),
    _row("Python", "CPython 3.14+", "PLANNED", "no evidence", "untested; do not claim"),
    _row("OS", "Linux (x86-64 VM)", "TESTED", "all recorded test/benchmark runs"),
    _row(
        "OS",
        "macOS / Windows",
        "PLANNED",
        "no CI run recorded",
        "stdlib-only core should port; unverified",
    ),
    # Databases (docs/database.md, feature-status M3)
    _row(
        "Database",
        "SQLite (stdlib sqlite3, WAL)",
        "TESTED",
        "docs/database.md; spanstack-database/orm test suites",
    ),
    _row(
        "Database",
        "PostgreSQL (psycopg, optional)",
        "TESTED",
        "live-tested 2026-12-21 vs PostgreSQL 16.2 (local socket, env-gated tests)",
        "TCP/password/SSL unverified",
    ),
    _row(
        "Database",
        "MySQL/MariaDB (pymysql, optional)",
        "SUBSET",
        "docs/database.md: SQL generation tested, live server NOT VERIFIED",
    ),
    _row(
        "Database",
        "SQL Server / Oracle / CockroachDB / MongoDB / Redis",
        "PLANNED",
        "docs/feature-status.md M3",
    ),
    # Frontends (feature-status M5)
    _row(
        "Frontend",
        "Vanilla (zero-install example)",
        "TESTED",
        "examples/fullstack-vanilla end-to-end",
    ),
    _row(
        "Frontend",
        "React / Next.js / Vue / Nuxt adapters",
        "TESTED",
        "generated apps npm-installed/typechecked/built/HTTP-smoke "
        "2026-12-21 (React 19, Vue 3.5, Next 16, Nuxt 4)",
        "not built in CI; render tests skip without frameworks installed",
    ),
    _row(
        "Frontend",
        "Angular/Svelte/Solid/Astro/Remix/... adapters",
        "PLANNED",
        "feature-status M5: registry entries only",
    ),
    _row(
        "Frontend",
        "JS SDKs @spanstack/client, @spanstack/auth, @spanstack/ai",
        "TESTED",
        "node --test with mock fetch/websocket (M5/M6)",
        "npm scope unverified, unpublished",
    ),
    _row(
        "Frontend",
        "Tailwind v4 / Bootstrap 5 styling manager",
        "TESTED",
        "built CSS verified 2026-12-21 (React+Tailwind, Vue+Bootstrap)",
    ),
    # AI providers (feature-status M6)
    _row(
        "AI provider",
        "local (offline stand-in)",
        "TESTED",
        "feature-status M6",
        "explicitly not a real model",
    ),
    _row(
        "AI provider",
        "OpenAI / Anthropic / Gemini / Mistral / Groq / Cohere / "
        "Ollama / LM Studio / llama.cpp / Hugging Face / OpenAI-compatible",
        "TESTED-MOCK",
        "feature-status M6: mock transport + recorded-shape contract tests; live APIs NOT VERIFIED",
    ),
    # Studio (feature-status M7, docs/studio.md)
    _row(
        "Studio",
        "Web UI served by framework (HTTP API + JS)",
        "TESTED",
        "spanstack-studio tests; node-tested helpers",
        "no real-browser test recorded",
    ),
    _row(
        "Studio",
        "Desktop shell (Tauri 2 + React)",
        "STRUCTURAL",
        "frontend tsc+vite build verified 2026-12-21; Tauri binary not built (no WebKitGTK)",
    ),
    _row(
        "Studio browser",
        "Chrome / Firefox / Safari / Edge",
        "PLANNED",
        "no browser-matrix test recorded",
        "standard HTML/JS only; per-browser status unverified",
    ),
    # Identity / enterprise (feature-status M11)
    _row(
        "Identity",
        "OIDC + OAuth2 presets (Google/Microsoft/GitHub)",
        "TESTED-MOCK",
        "docs/enterprise.md: in-process mock IdP, no live IdP",
    ),
    _row(
        "Identity",
        "SAML 2.0 SP",
        "SUBSET",
        "docs/enterprise.md: no canonicalization/encryption/metadata",
    ),
    _row("Identity", "LDAP / WebAuthn-passkeys", "PLANNED", "stubs raising NotImplementedError"),
    # Deployment targets (M11 scaling + M12 generators)
    _row(
        "Deployment",
        "Docker image / docker-compose",
        "STRUCTURAL",
        "spanstack_cli.deploy generators + static lint; docker build NOT-RUN (no Docker in VM)",
    ),
    _row(
        "Deployment",
        "Kubernetes manifests / Helm chart",
        "STRUCTURAL",
        "M11 kubernetes_manifests + M12 generators; not cluster-tested",
    ),
    _row(
        "Deployment",
        "Terraform module",
        "STRUCTURAL",
        "M12 skeleton; no provider configured, not validated",
    ),
    _row(
        "Deployment",
        "Fly.io / Render / Railway / Procfile",
        "STRUCTURAL",
        "M12 generated configs; never deployed to those platforms",
    ),
    _row(
        "Deployment",
        "GitHub Actions / GitLab CI workflows",
        "STRUCTURAL",
        "M12 generated workflows; CI never run (no push authorized)",
    ),
    _row(
        "Deployment",
        "Backup/restore (SQLite + files tar)",
        "TESTED",
        "spanstack_cli.deploy round-trip tests with checksum verification",
    ),
    _row(
        "Advanced",
        "GraphQL (spanstack-graphql)",
        "TESTED",
        "0.15 package tests + examples/advanced HTTP",
        "no subscriptions/interfaces/unions/SDL",
    ),
    _row(
        "Advanced",
        "OAuth2 social login (spanstack-oauth)",
        "TESTED-MOCK",
        "0.15 recorded-shape transport fixtures",
        "no live provider; id_token unverified",
    ),
    _row(
        "Advanced",
        "Mail SMTP (spanstack-mail)",
        "TESTED-MOCK",
        "0.15 fake smtp_factory tests",
        "no live SMTP",
    ),
    _row(
        "Advanced",
        "Storage local disk (spanstack-storage)",
        "TESTED",
        "0.15 local tests incl. signed URLs",
        "",
    ),
    _row(
        "Advanced",
        "Storage S3-compatible",
        "TESTED-MOCK",
        "0.15 SigV4 recomputed + mock transport",
        "no live bucket",
    ),
    _row(
        "Advanced",
        "Search FTS5 (spanstack-search)",
        "TESTED",
        "0.15 live SQLite FTS5 + LIKE fallback",
        "term-AND/prefix only",
    ),
    _row(
        "Advanced",
        "i18n 14 locales (spanstack-i18n)",
        "TESTED",
        "0.19 catalog/negotiation/plural/format tests",
        "Gregorian only; starter translations",
    ),
    _row(
        "Advanced",
        "Image (spanstack-image)",
        "SUBSET",
        "0.15 PNG-subset/EXIF/dimension tests",
        "Pillow adapter TESTED-MOCK",
    ),
    _row(
        "Advanced",
        "API toolkit (spanstack-api)",
        "TESTED",
        "0.15 middleware/health tests",
        "idempotency store process-local",
    ),
    _row("Advanced", "CLI make:* generators", "TESTED", "0.15 generate+compile tests", ""),
    _row(
        "Advanced",
        "Testing toolkit (spanstack-testing)",
        "TESTED",
        "0.15 factory/snapshot/DB tests",
        "",
    ),
    _row(
        "Advanced",
        "Realtime channels (spanstack-realtime)",
        "TESTED",
        "0.16 WS/SSE integration + JS client tests",
        "single-process in-memory broker",
    ),
    _row(
        "Advanced",
        "Notifications (spanstack-notifications)",
        "TESTED",
        "0.16 channel/inbox/preference tests",
        "SMS/push TESTED-MOCK",
    ),
    _row(
        "Advanced",
        "Payments/Stripe (spanstack-payments)",
        "TESTED-MOCK",
        "0.16 mock transport + signed webhook fixtures",
        "no live charges",
    ),
    _row(
        "Advanced",
        "Passkeys/WebAuthn (spanstack-passkeys)",
        "SUBSET",
        "0.16 synthetic authenticator ceremonies",
        "none + packed self-attestation only",
    ),
    _row("Advanced", "QR encoder (spanstack-qr)", "TESTED", "0.16 spec-table vectors", "no decode"),
    _row(
        "Advanced",
        "Money (spanstack-money)",
        "TESTED",
        "0.16 Decimal/allocation/format tests",
        "FX bring-your-own",
    ),
    _row("Advanced", "Workflow (spanstack-workflow)", "TESTED", "0.16 guard/audit/store tests", ""),
    _row(
        "Advanced",
        "Import/export (spanstack-importexport)",
        "TESTED",
        "0.16 streaming/report tests",
        "JSON import whole-document",
    ),
    _row(
        "Advanced",
        "PWA (spanstack-pwa)",
        "TESTED",
        "0.16 manifest/SW node --check tests",
        "push TESTED-MOCK, no payload encryption",
    ),
    _row("Advanced", "UI kit (spanstack-ui)", "TESTED", "0.16 render/a11y tests", "no hydration"),
    _row(
        "Advanced",
        "Analytics (spanstack-analytics)",
        "TESTED",
        "0.17 events/sessions/funnel/retention/privacy tests",
        "in-memory aggregation",
    ),
    _row(
        "Advanced",
        "Experiments (spanstack-experiments)",
        "TESTED",
        "0.17 bucketing/flags/z-test/chi-square known values",
        "in-memory tracking",
    ),
    _row(
        "Advanced",
        "Error tracking (spanstack-errors)",
        "SUBSET",
        "0.17 grouping/lifecycle/Sentry-envelope subset tests",
        "not a Sentry server",
    ),
    _row(
        "Advanced",
        "Backup (spanstack-backup)",
        "TESTED",
        "0.17 round-trip/checksum/encryption/rotation tests",
        "stdlib crypto construction, unaudited",
    ),
    _row(
        "Advanced",
        "Chunked uploads (spanstack-uploads)",
        "TESTED",
        "0.17 resume/checksum/expiry + JS client tests",
        "single-process lock",
    ),
    _row(
        "Advanced",
        "Geo (spanstack-geo)",
        "SUBSET",
        "0.17 geohash/distance/GeoJSON/SQLite radius tests",
        "timezone coarse subset; spherical earth",
    ),
    _row(
        "Advanced",
        "Calendar (spanstack-calendar)",
        "SUBSET",
        "0.17 RRULE/ICS/free-busy/DST tests",
        "RRULE subset matrix in docs",
    ),
    _row(
        "Advanced",
        "SEO (spanstack-seo)",
        "TESTED",
        "0.17 sitemap/robots/meta/JSON-LD/audit tests",
        "audit takes caller facts",
    ),
    _row(
        "Advanced",
        "Form builder (spanstack-forms)",
        "TESTED",
        "0.17 schema/render/wizard/CSRF/XSS tests",
        "no client JS toggling",
    ),
    _row(
        "Advanced",
        "Admin generator (spanstack-admin)",
        "TESTED",
        "0.17 CRUD/search/bulk/permission/audit tests",
        "no built-in auth; supply permission callback",
    ),
    _row(
        "Advanced",
        "E-commerce (spanstack-commerce)",
        "TESTED",
        "0.18 catalog/inventory/cart/coupon/tax/shipping/order tests",
        "in-memory; no payments",
    ),
    _row(
        "Advanced",
        "Booking (spanstack-booking)",
        "TESTED",
        "0.18 availability/slots/conflict/buffer/cancel tests",
        "in-memory; same-day windows",
    ),
    _row(
        "Advanced",
        "LMS (spanstack-lms)",
        "TESTED",
        "0.18 enrollment/progress/quiz/certificate tests",
        "snapshot store; no content hosting",
    ),
    _row(
        "Advanced",
        "Helpdesk (spanstack-helpdesk)",
        "TESTED",
        "0.18 ticket/SLA/assignment/CSAT tests",
        "wall-clock SLA; pull-based breach",
    ),
    _row(
        "Advanced",
        "Social (spanstack-social)",
        "TESTED",
        "0.18 follow/reaction/feed/block/privacy tests",
        "in-memory; feed scan",
    ),
    _row(
        "Advanced",
        "Chat (spanstack-chat)",
        "TESTED",
        "0.18 DM/group/receipts/typing/search/realtime-hook tests",
        "in-memory; no E2E/attachments",
    ),
    _row(
        "Advanced",
        "Revisions (spanstack-revisions)",
        "TESTED",
        "0.18 snapshot/diff/restore/blame/retention tests",
        "whole-record snapshots",
    ),
    _row(
        "Advanced",
        "ETL (spanstack-etl)",
        "TESTED",
        "0.18 connectors/mapping/checks/cursor/history tests",
        "no parallelism/scheduling",
    ),
    _row(
        "Advanced",
        "ML-lite (spanstack-ml)",
        "TESTED",
        "0.18 TF-IDF/NB/kNN/regression/recommend/metrics known values",
        "classical ML only; dense, small lexicons",
    ),
    _row(
        "Advanced",
        "Spans tools (spanstack-spans-tools)",
        "TESTED",
        "0.18 formatter idempotent on examples/linter/docgen tests",
        "token-based formatter; name-based lint",
    ),
    _row(
        "Advanced",
        "CRM (spanstack-crm)",
        "TESTED",
        "0.21 contacts/deals/activities/scoring/import-dedupe tests",
        "in-memory; rule scoring only",
    ),
    _row(
        "Advanced",
        "Forum (spanstack-forum)",
        "TESTED",
        "0.21 boards/threads/moderation/reputation/watch/search tests",
        "in-memory; no spam tooling",
    ),
    _row(
        "Advanced",
        "Wiki (spanstack-wiki)",
        "TESTED",
        "0.21 markdown XSS/revisions/backlinks/TOC/search/permission tests",
        "markdown subset; linear search",
    ),
    _row(
        "Advanced",
        "Surveys (spanstack-surveys)",
        "TESTED",
        "0.21 branching/token/results/export tests",
        "in-memory; no weighting/cross-tabs",
    ),
    _row(
        "Advanced",
        "Kanban (spanstack-kanban)",
        "TESTED",
        "0.21 fractional order/WIP/checklist/activity tests",
        "in-memory; archive-only",
    ),
    _row(
        "Advanced",
        "Reviews (spanstack-reviews)",
        "TESTED",
        "0.21 ratings/votes/moderation/aggregate/report tests",
        "verified flag caller-asserted",
    ),
    _row(
        "Advanced",
        "Media library (spanstack-media)",
        "TESTED",
        "0.21 registry/variant-plan/usage/alt-text/storage tests",
        "variant metadata only, no image processing",
    ),
    _row(
        "Advanced",
        "Rules engine (spanstack-rules)",
        "TESTED",
        "0.21 DSL/trace/priority/conflict tests",
        "actions are trusted host callables",
    ),
    _row(
        "Advanced",
        "Webhooks (spanstack-webhooks)",
        "TESTED-MOCK",
        "0.21 signing/retry/DLQ/verify tests, mock transport",
        "TESTED-MOCK; no real network",
    ),
    _row(
        "Advanced",
        "Privacy center (spanstack-privacy)",
        "TESTED",
        "0.21 consent/export/deletion/retention tests",
        "cookie unsigned; not a compliance claim",
    ),
    _row(
        "Advanced",
        "Invoicing (spanstack-invoicing)",
        "TESTED",
        "0.24 totals/payments/credit/aging/recurring/html tests",
        "in-memory; HTML not PDF",
    ),
    _row(
        "Advanced",
        "Inventory (spanstack-inventory)",
        "TESTED",
        "0.24 movements/transfer/FEFO/valuation/stocktake tests",
        "in-memory; one currency",
    ),
    _row(
        "Advanced",
        "HR (spanstack-hr)",
        "TESTED",
        "0.24 org/leave/attendance/documents tests",
        "in-memory; no payroll",
    ),
    _row(
        "Advanced",
        "POS (spanstack-pos)",
        "TESTED",
        "0.24 shifts/split-pay/refund/receipt/Z tests",
        "card recorded only",
    ),
    _row(
        "Advanced",
        "Listings (spanstack-listings)",
        "TESTED",
        "0.24 search/geo/favorites/inquiry/expiry tests",
        "in-memory; substring scan",
    ),
    _row(
        "Advanced",
        "Careers (spanstack-careers)",
        "TESTED",
        "0.24 jobs/pipeline/alerts/resume-meta tests",
        "metadata only",
    ),
    _row(
        "Advanced",
        "Events (spanstack-events)",
        "TESTED",
        "0.24 capacity/holds/waitlist/check-in/revenue tests",
        "in-memory; bearer codes",
    ),
    _row(
        "Advanced",
        "Donations (spanstack-donations)",
        "TESTED",
        "0.24 campaign/pledge/fee/receipt/refund tests",
        "in-memory; no charging",
    ),
    _row(
        "Advanced",
        "Memberships (spanstack-memberships)",
        "TESTED",
        "0.24 lifecycle/proration/dunning/MRR tests",
        "host collects charges",
    ),
    _row(
        "Advanced",
        "Loyalty (spanstack-loyalty)",
        "TESTED",
        "0.24 earn/redeem/tier/expiry/coupon/ledger tests",
        "sequential coupon codes",
    ),
    _row(
        "MVC",
        "spanstack-mvc Model/View/Controller",
        "TESTED",
        "0.22 spanstack-mvc package tests",
        "Model/View/Controller base classes",
    ),
    _row(
        "MVC",
        ".spans view engine (layouts/sections/escaped output)",
        "TESTED",
        "0.22 ViewEngine tests; generated-project home/hello/posts pages",
        "@view/@extends/@section/@yield, {{ }} escaping",
    ),
    _row(
        "MVC",
        "Web resource routes (Application.mvc/mvc_resource, Route facade)",
        "TESTED",
        "0.22 mvc_resource route tests",
        "index/create/store/show/edit/update/destroy",
    ),
    _row(
        "MVC",
        "make:model/controller/view/mvc generators",
        "TESTED",
        "0.22 spanstack-cli generator tests (paths, dry-run/force, scaffolds)",
        "make:mvc writes model+controller+views+routes snippet",
    ),
    _row(
        "MVC",
        "spanstack new MVC default + --api legacy",
        "TESTED",
        "0.22 spanstack-cli new-project tests (MVC structure/routes, --api legacy)",
        "default new is MVC (0.22); --api keeps the previous style",
    ),
    _row(
        "Templates",
        "Ready-made templates CLI (spanstack templates / new --template)",
        "TESTED",
        "0.23 registry/generation/CLI tests (MVC layout, .spans shells); templates remain opt-in, "
        "default new is MVC (0.22), --api keeps the previous style",
        "opt-in only; vendored standalone apps",
    ),
    _row(
        "Templates",
        "SaaS template (workspaces/roles/mock billing)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "billing MOCK (FakeGateway); single-process",
    ),
    _row(
        "Templates",
        "Store template (commerce storefront)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "no real payments; JSON document store",
    ),
    _row(
        "Templates",
        "Booking template (slots/appointments)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "resource timezones; single-process",
    ),
    _row(
        "Templates",
        "LMS template (courses/quizzes/certificates)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "text lessons; starter content",
    ),
    _row(
        "Templates",
        "Helpdesk template (tickets/SLA/CSAT)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "in-app notifications only",
    ),
    _row(
        "Templates",
        "Social template (feed/follow/mentions)",
        "TESTED",
        "0.23 generated MVC app tests + real-HTTP smoke",
        "fan-out on read; no media uploads",
    ),
]

SEMVER_POLICY = """\
Semver policy (applies from 1.0.0; alpha rules until then):
- MAJOR: breaking public API changes. MINOR: backward-compatible
  features. PATCH: backward-compatible fixes.
- Alpha (0.x.0-alpha): minor bumps may break APIs; every break must be
  called out in CHANGELOG.md so `spanstack upgrade check` can surface it.
  No stability promise is made for alpha releases.
- Public API = documented names in package `__all__` / docs. Anything
  underscore-prefixed, or in a module marked internal, may change.
- Deprecation: a public API is deprecated for at least one MINOR
  release (with a runtime warning + CHANGELOG note naming the
  replacement) before removal in the next MAJOR (post-1.0) or next
  alpha minor (pre-1.0, still with the warning first where feasible).
- LTS: PLANNED. No LTS line exists yet; the first LTS decision is
  gated on 1.0.0 + the section 0.8 public-launch checks
  (trademark/domain/namespace/CI/hosting). Until then only the latest
  alpha is supported.
"""

DEPRECATION_POLICY = SEMVER_POLICY  # single source; kept as a named alias


def compatibility_matrix() -> list[dict[str, str]]:
    """Deep copy of the matrix rows {category, item, status, evidence, notes}."""
    return copy.deepcopy(COMPATIBILITY_MATRIX)


def render_compatibility_markdown(
    matrix: list[dict[str, str]] | None = None,
) -> str:
    """Render docs/compatibility.md content from the matrix data."""
    rows = matrix if matrix is not None else COMPATIBILITY_MATRIX
    lines = [
        "# Compatibility matrix",
        "",
        "Machine-generated from `spanstack_cli.compat.COMPATIBILITY_MATRIX`",
        "(`render_compatibility_markdown()`); edit the data, not this file.",
        "Statuses: **TESTED** (tests ran) · **TESTED-MOCK** (mock transport",
        "only) · **TEMPLATE-ONLY** (generated files asserted, never built) ·",
        "**SUBSET** (partial implementation) · **STRUCTURAL** (generated,",
        "never applied/deployed) · **PLANNED** (not implemented). A status",
        "is never stronger than its evidence column.",
        "",
    ]
    categories: list[str] = []
    for r in rows:
        if r["category"] not in categories:
            categories.append(r["category"])
    for cat in categories:
        lines += [
            f"## {cat}",
            "",
            "| Item | Status | Evidence | Notes |",
            "| --- | --- | --- | --- |",
        ]
        for r in rows:
            if r["category"] != cat:
                continue
            lines.append(f"| {r['item']} | {r['status']} | {r['evidence']} | {r['notes']} |")
        lines.append("")
    lines += [
        "## Versioning, deprecation, LTS",
        "",
        SEMVER_POLICY,
        "",
        "## Upgrading",
        "",
        "Run `spanstack upgrade check --from <old> --to <new>`; it parses",
        "CHANGELOG.md between the two versions and lists breaking /",
        "migration notes (keyword heuristic over the changelog text,",
        "so read the full entries it points at).",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Upgrade checker
# --------------------------------------------------------------------------

_VERSION_RE = re.compile(r"^##\s+(\d+\.\d+\.\d+(?:-alpha|-beta|-rc\.\d+|a\d+|b\d+)?)\b")
_BREAKING_RE = re.compile(
    r"(?i)\b(breaking|removed|removes|renamed|renames|dropped|no longer|"
    r"must now|migration required|incompatible|deprecated|"
    r"not (?:yet )?(?:verified|checked|cleared|cluster-tested|published))\b"
)


def _version_key(version: str) -> tuple[int, int, int, int]:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-alpha|a\d+)?", version.strip())
    if not m:
        m2 = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-(?:beta|rc\.\d+)|b\d+)?", version.strip())
        if not m2:
            raise ValueError(f"unparsable version {version!r}")
        m = m2
    pre = 0 if ("alpha" in version or re.search(r"a\d+$", version)) else 1
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre)


def parse_changelog(text: str) -> list[dict[str, Any]]:
    """[{version, title, notes: [bullet/paragraph lines]}] newest first,
    as they appear in CHANGELOG.md."""
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        m = _VERSION_RE.match(line)
        if m:
            current = {"version": m.group(1), "title": line[3:].strip(), "notes": []}
            entries.append(current)
        elif current is not None and line.strip():
            current["notes"].append(line.strip())
    return entries


def upgrade_check(
    from_version: str,
    to_version: str,
    changelog_path: str | Path = "CHANGELOG.md",
) -> dict[str, Any]:
    """Breaking/migration notes between two versions, from CHANGELOG.md.

    Includes every release ``> from_version`` and ``<= to_version``.
    ``breaking_notes`` is a keyword heuristic (removed/renamed/no longer/
    not verified/...); ``entries`` carries the full notes to read.
    """
    path = Path(changelog_path)
    if not path.is_file():
        raise FileNotFoundError(f"changelog not found: {path}")
    lo, hi = _version_key(from_version), _version_key(to_version)
    if hi < lo:
        raise ValueError(f"to_version {to_version} is older than {from_version}")
    entries = [
        e
        for e in parse_changelog(path.read_text(encoding="utf-8"))
        if lo < _version_key(e["version"]) <= hi
    ]
    entries.sort(key=lambda e: _version_key(e["version"]))
    breaking: list[dict[str, str]] = []
    for e in entries:
        for note in e["notes"]:
            if _BREAKING_RE.search(note):
                breaking.append({"version": e["version"], "note": note})
    return {
        "from": from_version,
        "to": to_version,
        "releases": [e["version"] for e in entries],
        "entries": entries,
        "breaking_notes": breaking,
        "advice": (
            "Read the full entries; alpha minors may break APIs "
            "(see semver policy). Back up before upgrading."
            if entries
            else "No releases between these versions in the changelog."
        ),
    }
