# Registry of OPTIONAL ready-made full-stack app templates.
#
# Templates are strictly opt-in: `spanstack new <name>` without
# `--template` keeps the original minimal project generator.  Only
# `spanstack new <name> --template <id>` (or `spanstack templates` to
# list them) touches this module.  Every template is a complete,
# runnable MVC application (app/models, app/views .spans,
# app/controllers, public/ assets) built with Spanstack itself
# (see docs/templates.md).
from __future__ import annotations

from dataclasses import dataclass

# Framework modules every generated template vendors (MVC core).
BASE_VENDOR_MODULES: tuple[str, ...] = (
    "spanstack_core",
    "spanstack_mvc",
    "spanstack_http",
    "spanstack_routing",
    "spanstack_templates",
    "spanstack_validation",
    "spanstack_database",
    "spanstack_orm",
    "spanstack_auth",
    "spanstack_frontend",
    "spanstack_i18n",
    "spanstack_money",
    "spanstack_notifications",
    "spanstack_ui",
)

# JS SDKs copied into the generated app's sdk/ directory and served at
# /sdk/... by the app (no build step, no npm install).
JS_SDKS: tuple[str, ...] = ("client", "auth", "i18n")


@dataclass(frozen=True)
class TemplateSpec:
    """One ready-made template in the catalog."""

    id: str
    title: str
    description: str
    features: tuple[str, ...]
    vendor_modules: tuple[str, ...] = ()
    demo_accounts: tuple[str, ...] = ()

    @property
    def all_vendor_modules(self) -> tuple[str, ...]:
        seen: list[str] = []
        for module in BASE_VENDOR_MODULES + self.vendor_modules:
            if module not in seen:
                seen.append(module)
        return tuple(seen)


TEMPLATES: tuple[TemplateSpec, ...] = (
    TemplateSpec(
        id="saas",
        title="SaaS Starter",
        description="Multi-workspace SaaS: auth, teams, roles, dashboard, "
        "settings, mock billing and notifications.",
        features=(
            "Register/login with rotating refresh tokens",
            "Workspaces (teams) with owner/admin/member roles and invites",
            "Dashboard with workspace stats and activity feed",
            "Workspace settings and member management",
            "Billing page with plans and mock checkout (spanstack-payments FakeGateway)",
            "In-app notifications",
        ),
        vendor_modules=("spanstack_payments",),
        demo_accounts=("owner@demo.local / demo-password-123 (workspace owner)",),
    ),
    TemplateSpec(
        id="store",
        title="Store",
        description="E-commerce storefront: catalog, cart, checkout, orders "
        "and admin product management (spanstack-commerce).",
        features=(
            "Public catalog with search and categories",
            "Cart with coupons, tax and shipping totals (exact Money math)",
            "Checkout with inventory reservation (no oversell)",
            "Customer order history; admin product/order management",
            "Seeded demo catalog and demo admin/customer accounts",
        ),
        vendor_modules=("spanstack_commerce",),
        demo_accounts=(
            "admin@demo.local / demo-password-123 (admin)",
            "customer@demo.local / demo-password-123 (customer)",
        ),
    ),
    TemplateSpec(
        id="booking",
        title="Booking",
        description="Appointment booking: services, resources, availability, "
        "slot picker, cancellations and admin schedule (spanstack-booking).",
        features=(
            "Services and bookable resources with weekly availability",
            "Timezone-aware slot picker with conflict detection",
            "Book, view and cancel appointments (cancellation policy)",
            "Admin schedule view and resource management",
            "Seeded demo services/resources and demo accounts",
        ),
        vendor_modules=("spanstack_booking", "spanstack_calendar"),
        demo_accounts=(
            "admin@demo.local / demo-password-123 (admin)",
            "customer@demo.local / demo-password-123 (customer)",
        ),
    ),
    TemplateSpec(
        id="lms",
        title="LMS / Courses",
        description="Online courses: catalog, lessons, enrollment, progress, "
        "quizzes with grading and certificates (spanstack-lms).",
        features=(
            "Course catalog with modules and lessons",
            "Enrollment, lesson progress tracking",
            "Quizzes (multiple choice / true-false / short answer) with grading",
            "Completion certificates with verification codes",
            "Instructor course management; seeded demo course",
        ),
        vendor_modules=("spanstack_lms",),
        demo_accounts=(
            "instructor@demo.local / demo-password-123 (instructor)",
            "student@demo.local / demo-password-123 (student)",
        ),
    ),
    TemplateSpec(
        id="helpdesk",
        title="Helpdesk",
        description="Support desk: ticket submission, agent queue, replies and "
        "internal notes, SLA badges and CSAT (spanstack-helpdesk).",
        features=(
            "Customers submit and track tickets",
            "Agent queue with assignment, priorities and SLA badges",
            "Public replies vs internal notes (never shown to customers)",
            "Canned replies and CSAT satisfaction ratings",
            "Seeded demo tickets and demo accounts",
        ),
        vendor_modules=("spanstack_helpdesk",),
        demo_accounts=(
            "agent@demo.local / demo-password-123 (agent)",
            "customer@demo.local / demo-password-123 (customer)",
        ),
    ),
    TemplateSpec(
        id="social",
        title="Social",
        description="Social network: profiles, follow, posts feed, likes, "
        "comments, bookmarks and mentions (spanstack-social).",
        features=(
            "Profiles with follow/unfollow and private-account requests",
            "Posts feed (fan-out on read) with likes and comments",
            "Bookmarks and @mention parsing with notifications",
            "Blocks/mutes and privacy checks",
            "Seeded demo users and posts",
        ),
        vendor_modules=("spanstack_social",),
        demo_accounts=(
            "demo@demo.local / demo-password-123",
            "sara@demo.local / demo-password-123",
        ),
    ),
)

_BY_ID = {spec.id: spec for spec in TEMPLATES}


def list_templates() -> tuple[TemplateSpec, ...]:
    return TEMPLATES


def get_template(template_id: str) -> TemplateSpec:
    try:
        return _BY_ID[template_id]
    except KeyError:
        known = ", ".join(sorted(_BY_ID))
        raise ValueError(
            f"unknown template {template_id!r}; available templates: {known} "
            "(run `spanstack templates` to see the catalog)"
        ) from None
