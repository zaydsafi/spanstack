# spanstack-ui: component rendering, accessibility wiring, XSS escaping.
import pytest
from spanstack_ui import (
    BRAND,
    Alert,
    Badge,
    Breadcrumb,
    Button,
    Card,
    Checkbox,
    Form,
    Input,
    Modal,
    Nav,
    Pagination,
    SafeString,
    Select,
    Table,
    Tabs,
    Textarea,
    brand_css,
    esc,
    join_html,
    mark_safe,
    modal_trigger,
    showcase_page,
    style_tag,
    tabs_script,
    template_helpers,
)

XSS = '<script>alert("x")</script>'


def test_button_variants_and_link():
    assert 'class="ss-btn ss-btn--primary"' in Button("Save")
    assert "ss-btn--danger" in Button("Delete", variant="danger", size="lg")
    assert "ss-btn--sm" in Button("Go", size="sm")
    link = Button("Docs", href="/docs")
    assert link.startswith('<a class="ss-btn') and 'href="/docs"' in link
    submit = Button("Send", type="submit", disabled=True)
    assert 'type="submit"' in submit and "disabled" in submit
    disabled_link = Button("Docs", href="/docs", disabled=True)
    assert 'aria-disabled="true"' in disabled_link and "href" not in disabled_link
    with pytest.raises(ValueError):
        Button("Save", variant="shiny")


def test_button_escapes_label_and_attrs():
    html = Button(XSS, attrs={"title": '"><img src=x onerror=alert(1)>'})
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<img" not in html
    assert "&quot;" in html


def test_input_label_help_and_error_wiring():
    html = Input(
        "email",
        label="Email",
        type="email",
        required=True,
        help_text="We never share it.",
        error="Email is invalid.",
        value="a@b",
    )
    assert '<label class="ss-label" for="ss-email">Email' in html
    assert 'id="ss-email"' in html and 'name="email"' in html
    assert 'aria-invalid="true"' in html
    assert 'aria-describedby="ss-email-help ss-email-error"' in html
    assert '<p class="ss-help" id="ss-email-help">' in html
    assert '<p class="ss-error" id="ss-email-error" role="alert">Email is invalid.</p>' in html
    assert "required" in html and 'value="a@b"' in html


def test_input_escapes_value_and_validates_type():
    html = Input("q", label="Search", value='"><script>alert(1)</script>')
    assert "<script>" not in html
    assert "&quot;&gt;&lt;script&gt;" in html
    with pytest.raises(ValueError):
        Input("q", type="checkbox")  # use Checkbox instead
    hidden = Input("token", type="hidden", value="abc")
    assert hidden.startswith("<input") and "ss-field" not in hidden


def test_textarea_escapes_content():
    html = Textarea("notes", label="Notes", value="</textarea>" + XSS, rows=3)
    assert "</textarea><script>" not in html
    assert "&lt;/textarea&gt;" in html
    assert 'rows="3"' in html
    with pytest.raises(ValueError):
        Textarea("notes", rows=0)


def test_select_options_selected_and_placeholder():
    html = Select(
        "plan",
        [("free", "Free"), ("pro", "Pro <b>plan</b>")],
        label="Plan",
        selected="pro",
        placeholder="Choose a plan",
    )
    assert '<label class="ss-label" for="ss-plan">Plan</label>' in html
    assert '<option value="" disabled>Choose a plan</option>' in html
    assert '<option value="pro" selected>Pro &lt;b&gt;plan&lt;/b&gt;</option>' in html
    dict_options = Select("lang", [{"value": "ps", "label": "Pashto"}], selected="ps")
    assert '<option value="ps" selected>Pashto</option>' in dict_options


def test_checkbox_checked_and_label():
    html = Checkbox("terms", label="I agree", checked=True, required=True)
    assert 'type="checkbox"' in html and "checked" in html and "required" in html
    assert '<label class="ss-label" for="ss-terms">I agree' in html
    assert 'value="1"' in html


def test_form_csrf_and_method():
    html = Form(
        [Input("name", label="Name"), Button("Save", type="submit")],
        action="/save",
        csrf_token='tok"en',
    )
    assert html.startswith('<form action="/save" method="post">')
    assert 'name="csrf_token" value="tok&quot;en"' in html
    with pytest.raises(ValueError):
        Form("x", method="delete")


def test_table_semantics_and_dict_rows():
    html = Table(
        [("name", "Name"), ("role", "Role")],
        [{"name": "Ada", "role": "Admin"}, {"name": XSS, "role": "Viewer"}],
        caption="Members",
        striped=True,
        row_header=True,
    )
    assert "<caption>Members</caption>" in html
    assert '<th scope="col">Name</th>' in html
    assert '<th scope="row">Ada</th>' in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "ss-table--striped" in html


def test_table_sequence_rows_empty_and_safe_cells():
    html = Table(["A", "B"], [[Badge("New", variant="primary"), 42]])
    assert '<span class="ss-badge ss-badge--primary">New</span>' in html
    assert "<td>42</td>" in html
    empty = Table(["A", "B"], [], empty_message="Nothing here.")
    assert '<td colspan="2">Nothing here.</td>' in empty


def test_card_structure_and_escaping():
    html = Card("Body " + XSS, title="Title <b>", footer=Button("Open", href="/x"))
    assert html.startswith('<section class="ss-card">')
    assert '<h2 class="ss-card__title">Title &lt;b&gt;</h2>' in html
    assert "<script>" not in html
    assert 'class="ss-card__footer"' in html
    with pytest.raises(ValueError):
        Card("x", heading_level=9)


def test_alert_roles_and_dismiss():
    assert 'role="status"' in Alert("Saved", variant="success")
    danger = Alert("Failed", variant="danger", title="Error.", dismissible=True)
    assert 'role="alert"' in danger
    assert 'aria-label="Dismiss"' in danger
    assert "<strong>Error.</strong>" not in danger  # title is a span, text escaped
    assert "Error." in danger
    assert XSS not in Alert(XSS)
    with pytest.raises(ValueError):
        Alert("x", variant="loud")


def test_badge_variants():
    assert Badge("New") == '<span class="ss-badge">New</span>'
    assert "ss-badge--danger" in Badge("Down", variant="danger")
    assert "<b>" not in Badge("<b>bold</b>")


def test_modal_dialog_semantics():
    html = Modal(
        "confirm",
        "Delete item?",
        "This cannot be undone.",
        footer=Button("Delete", variant="danger"),
    )
    assert html.startswith('<dialog class="ss-modal" id="confirm"')
    assert 'aria-labelledby="confirm-title"' in html
    assert '<h2 class="ss-modal__title" id="confirm-title">Delete item?</h2>' in html
    assert '<form method="dialog">' in html
    assert 'aria-label="Close"' in html
    assert " open" not in html.split(">")[0]
    assert " open" in Modal("m", "T", "B", open=True).split(">")[0]
    with pytest.raises(ValueError):
        Modal('bad"id', "T", "B")


def test_modal_trigger_wiring():
    html = modal_trigger("Open", "confirm")
    assert 'aria-haspopup="dialog"' in html
    assert 'aria-controls="confirm"' in html
    assert "showModal()" in html
    with pytest.raises(ValueError):
        modal_trigger("Open", "x');alert(1);//")


def test_nav_active_link():
    html = Nav("Spanstack", [("Home", "/", True), ("Docs", "/docs")])
    assert '<nav aria-label="Main">' in html
    assert '<a class="ss-nav__link" href="/" aria-current="page">Home</a>' in html
    assert 'href="/docs" aria-current' not in html
    assert "ss-nav__mark" in html
    assert XSS not in Nav(XSS, [])


def test_breadcrumb_current_page():
    html = Breadcrumb([("Home", "/"), ("Settings", "/settings"), ("Profile", None)])
    assert '<nav class="ss-breadcrumb" aria-label="Breadcrumb"><ol>' in html
    assert '<li><a href="/">Home</a></li>' in html
    assert '<li aria-current="page">Profile</li>' in html
    assert 'href="/settings"' in html


def test_pagination_window_and_states():
    html = Pagination(6, 20, url_template="/items?page={page}")
    assert '<nav class="ss-pagination" aria-label="Pagination">' in html
    assert 'aria-current="page"' in html and ">6</a>" in html
    assert 'rel="prev"' in html and 'href="/items?page=5"' in html
    assert 'rel="next"' in html and 'href="/items?page=7"' in html
    assert "&hellip;" in html  # ellipsis between 1 and the window / window and 20
    first = Pagination(1, 3)
    assert 'aria-disabled="true"' in first  # previous disabled
    last = Pagination(3, 3, url_for=lambda n: f"/p/{n}")
    assert 'href="/p/2"' in last
    with pytest.raises(ValueError):
        Pagination(0, 3)
    with pytest.raises(ValueError):
        Pagination(4, 3)


def test_tabs_aria_pattern():
    html = Tabs(
        "settings",
        [("Profile", "Profile panel"), ("Billing", "Billing panel")],
        active=1,
        aria_label="Settings sections",
    )
    assert 'role="tablist"' in html and 'aria-label="Settings sections"' in html
    assert 'id="settings-tab-1" aria-selected="true"' in html
    assert 'aria-controls="settings-panel-1"' in html
    assert 'id="settings-panel-1" aria-labelledby="settings-tab-1" tabindex="0">' in html
    assert 'id="settings-panel-0" aria-labelledby="settings-tab-0" tabindex="0" hidden>' in html
    assert 'tabindex="-1"' in html  # roving tabindex on inactive tab
    assert "ArrowRight" in tabs_script()
    with pytest.raises(ValueError):
        Tabs("t", [])
    with pytest.raises(ValueError):
        Tabs("t", [("A", "a")], active=2)


def test_brand_css_themes_and_palette():
    css = brand_css()
    for color in ("#6366F1", "#8B5CF6", "#06B6D4", "#101426"):
        assert color in css
    assert BRAND == {"indigo": "#6366F1", "violet": "#8B5CF6", "cyan": "#06B6D4", "navy": "#101426"}
    assert '[data-theme="dark"]' in css
    assert "prefers-color-scheme: dark" in css
    assert "--ss-bg" in css and "var(--ss-" in css
    assert "Space Grotesk" in css and "Inter" in css
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    assert "</style>" not in css
    assert style_tag().startswith("<style>") and style_tag().endswith("</style>")


def test_escaping_helpers_and_nesting():
    assert esc('<a href="x">&') == "&lt;a href=&quot;x&quot;&gt;&amp;"
    nested = Card(join_html(Button("Go"), " ", Badge("New")), title="T")
    assert '<button class="ss-btn' in nested  # SafeString children not re-escaped
    assert "&lt;button" not in nested
    assert isinstance(Button("Go"), SafeString)
    raw = Card(mark_safe("<strong>trusted</strong>"))
    assert "<strong>trusted</strong>" in raw


def test_template_helpers_dict():
    helpers = template_helpers()
    for name in (
        "button",
        "input",
        "table",
        "card",
        "modal",
        "alert",
        "badge",
        "pagination",
        "nav",
        "breadcrumb",
        "tabs",
        "brand_css",
        "style_tag",
    ):
        assert callable(helpers[name]), name
    assert "ss-btn" in helpers["button"]("Save")
    assert "#6366F1" in helpers["brand_css"]()


def test_showcase_page_is_complete_document():
    page = showcase_page()
    assert page.startswith("<!DOCTYPE html>")
    assert '<html lang="en" data-theme="dark">' in page
    assert "<title>Spanstack UI</title>" in page
    for marker in (
        "ss-nav",
        "ss-breadcrumb",
        "ss-alert",
        "ss-card",
        "ss-table",
        "ss-tabs",
        "ss-pagination",
        "ss-modal",
        "ss-btn--primary",
        'role="tablist"',
        'aria-current="page"',
        "<dialog",
    ):
        assert marker in page, marker
    assert XSS not in page
    light = showcase_page(theme="light", title="Demo <x>")
    assert 'data-theme="light"' in light
    assert "<title>Demo &lt;x&gt;</title>" in light
    with pytest.raises(ValueError):
        showcase_page(theme="neon")
