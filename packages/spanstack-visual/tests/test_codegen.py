# Code generation: golden output per target, styling variants,
# manual-edit preservation, unsupported reporting, injection safety,
# and the runnable example site against a test API.
import http.server
import json
import threading
import urllib.request
from pathlib import Path

import pytest
from spanstack_visual import (
    VisualError,
    generate,
    make_node,
    new_project,
    validate_project,
    write_generated,
)

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "visual-site"


def fixture_project():
    """Small deterministic project used for golden assertions."""
    stat = make_node("stat", {"label": "Projects", "value": "0"}, node_id="stat-1")
    stat["bindings"] = {"value": {"endpoint": "/api/stats", "jsonPath": "projects"}}
    posts = make_node(
        "list",
        {"items": []},
        children=[
            make_node("card", {"title": "{{title}}", "text": "{{excerpt}}"}, node_id="card-1"),
        ],
        node_id="list-1",
    )
    posts["bindings"] = {"repeat": {"endpoint": "/api/posts", "jsonPath": "posts"}}
    form = make_node(
        "form",
        {"endpoint": "/api/auth/login", "method": "POST"},
        children=[
            make_node(
                "input", {"label": "Email", "name": "email", "inputType": "email"}, node_id="in-1"
            ),
            make_node("submit", {"text": "Sign in"}, node_id="sub-1"),
        ],
        node_id="form-1",
    )
    form["events"] = {"submit": {"endpoint": "/api/auth/login", "method": "POST"}}
    root = make_node(
        "section",
        children=[
            make_node(
                "heading",
                {"text": "Hello Spanstack", "level": 1},
                node_id="h-1",
                styles={"color": "var(--color-primary)"},
            ),
            stat,
            posts,
            form,
        ],
        node_id="root-1",
    )
    root["responsive"] = {"tablet": {}, "mobile": {"padding": "0.5rem"}}
    project = new_project("Fixture", project_id="fixture")
    project["pages"] = [{"id": "home", "name": "Home", "route": "/", "root": root}]
    return validate_project(project)


def test_html_golden():
    result = generate(fixture_project(), "html")
    files = result["files"]
    assert set(files) == {"index.html", "styles.css", "app.js", "README.md"}
    index = files["index.html"]
    assert index.startswith("<!-- spanstack:generated sha256=")
    assert "<title>Home — Fixture</title>" in index
    assert '<h1 class="ss-heading ss-node-h-1">Hello Spanstack</h1>' in index
    assert 'data-bind-endpoint="/api/stats" data-bind-path="projects"' in index
    assert 'data-bind-repeat="/api/posts" data-bind-path="posts"' in index
    assert "data-bind-template" in index and "{{title}}" in index
    assert 'data-spanstack-form="" data-endpoint="/api/auth/login" data-method="POST"' in index
    css = files["styles.css"]
    assert "--color-primary: #6366F1;" in css
    assert ".ss-node-h-1 { color: var(--color-primary); }" in css
    assert "@media (max-width: 640px)" in css and ".ss-node-root-1" in css
    app_js = files["app.js"]
    assert 'localStorage.getItem("spanstack_token")' in app_js
    assert "data-spanstack-form" in app_js and "data-bind-repeat" in app_js
    assert result["report"]["unsupported"] == []


@pytest.mark.parametrize(
    "target,expected_files,needles",
    [
        (
            "react",
            {"src/App.tsx", "src/pages/Home.tsx", "src/styles.css"},
            [
                "export default function HomePage()",
                "useState",
                "bound_stat_1_value",
                "bound_list_1_repeat.map",
                "{item.title}",
                'submitForm(event, "/api/auth/login"',
            ],
        ),
        (
            "next",
            {"app/page.tsx", "app/layout.tsx", "app/globals.css"},
            ['"use client";', "export default function HomePage()"],
        ),
        (
            "vue",
            {"src/App.vue", "src/pages/Home.vue", "src/styles.css"},
            [
                "<script setup",
                "onMounted",
                'v-for="(item, index) in bound_list_1_repeat"',
                "{{ item.title }}",
                "@submit.prevent",
            ],
        ),
        ("nuxt", {"pages/index.vue", "assets/css/main.css"}, ["<script setup", "{{ item.title }}"]),
        (
            "angular",
            {
                "src/app/home/home.component.ts",
                "src/app/home/home.component.html",
                "src/app/home/home.component.css",
            },
            ["export class HomeComponent", "*ngFor", "{{ item.title }}"],
        ),
        (
            "svelte",
            {"src/routes/+page.svelte", "src/app.css"},
            ["{#each bound_list_1_repeat as item}", "{item.title}", "on:submit|preventDefault"],
        ),
    ],
)
def test_framework_targets_golden(target, expected_files, needles):
    result = generate(fixture_project(), target)
    assert expected_files <= set(result["files"])
    joined = "\n".join(result["files"].values())
    for needle in needles:
        assert needle in joined, (target, needle)
    assert result["report"]["target"] == target


def test_styling_variants_html_and_react():
    tailwind = generate(fixture_project(), "html", "tailwind")
    assert "cdn.tailwindcss.com" in tailwind["files"]["index.html"]
    assert any("Tailwind Play CDN" in w for w in tailwind["report"]["warnings"])
    bootstrap = generate(fixture_project(), "html", "bootstrap")
    assert "bootstrap@5" in bootstrap["files"]["index.html"]
    react_tw = generate(fixture_project(), "react", "tailwind")
    assert any("Tailwind is configured" in w for w in react_tw["report"]["warnings"])
    landing = new_project("Landing", "landing")
    tw_html = generate(landing, "html", "tailwind")["files"]["index.html"]
    assert "bg-indigo-500" in tw_html  # button mapping
    bs_html = generate(landing, "html", "bootstrap")["files"]["index.html"]
    assert "btn btn-primary" in bs_html


def test_unsupported_styling_and_features_reported():
    result = generate(fixture_project(), "vue", "tailwind")
    assert any(
        "styling 'tailwind' is not supported for target 'vue'" in entry
        for entry in result["report"]["unsupported"]
    )
    chart_project = new_project("Charts")
    chart_project["pages"][0]["root"]["children"] = [make_node("chart", {})]
    chart = generate(validate_project(chart_project), "html")
    assert any("chart:" in entry for entry in chart["report"]["unsupported"])
    assert "ss-chart-bar" in chart["files"]["index.html"]
    with pytest.raises(VisualError, match="unknown target"):
        generate(fixture_project(), "ember")
    with pytest.raises(VisualError, match="unknown styling"):
        generate(fixture_project(), "html", "sass")


def test_manual_edit_preservation(tmp_path):
    files = generate(fixture_project(), "html")["files"]
    report = write_generated(files, tmp_path)
    assert set(report["written"]) == set(files) and not report["conflicts"]
    # Regenerating identical output is a no-op.
    again = write_generated(files, tmp_path)
    assert set(again["unchanged"]) == set(files)
    # Manual edit -> conflict, file preserved.
    index = tmp_path / "index.html"
    index.write_text(index.read_text() + "\n<!-- my edit -->\n")
    conflict = write_generated(files, tmp_path)
    assert conflict["conflicts"] == ["index.html"]
    assert "my edit" in index.read_text()
    forced = write_generated(files, tmp_path, force=True)
    assert "index.html" in forced["written"]
    assert "my edit" not in index.read_text()
    # A pre-existing file without a marker is also protected.
    (tmp_path / "styles.css").write_text("/* hand written */\n")
    assert write_generated(files, tmp_path)["conflicts"] == ["styles.css"]
    with pytest.raises(VisualError, match="escapes"):
        write_generated({"../evil.txt": "x"}, tmp_path)


def test_script_injection_via_props_is_escaped():
    project = new_project("Evil")
    project["pages"][0]["root"]["children"] = [
        make_node(
            "heading",
            {"text": "<script>alert(1)</script>", "level": 1},
            styles={"color": "red; } </style><script>alert(2)</script>"},
        ),
        make_node("button", {"text": 'x" onmouseover="alert(3)', "href": "javascript:alert(4)"}),
        make_node(
            "image",
            {"src": "data:text/html,<script>alert(5)</script>", "alt": '"><svg onload=alert(6)>'},
        ),
    ]
    project = validate_project(project)
    for target in ("html", "react", "vue", "svelte", "angular"):
        joined = "\n".join(generate(project, target)["files"].values())
        assert "<script>alert(1)</script>" not in joined, target
        assert "javascript:alert" not in joined, target
        assert "data:text/html" not in joined, target
        # The quote stays inert text content, never an attribute.
        assert 'href="#" onmouseover' not in joined, target
        assert "<svg onload" not in joined, target
    html = generate(project, "html")["files"]["index.html"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert 'href="#"' in html


def test_example_project_generates_committed_output():
    project = json.loads((EXAMPLE / "project.json").read_text())
    routes = {page["route"] for page in project["pages"]}
    assert routes == {"/", "/login", "/dashboard"}
    result = generate(project, "html")
    for name, content in result["files"].items():
        committed = (EXAMPLE / "generated" / name).read_text()
        assert committed == content, name
    react = generate(project, "react", component_per_file=True)["files"]
    assert "src/components/CtaBanner.tsx" in react
    vue = generate(project, "vue", component_per_file=True)["files"]
    assert "src/components/CtaBanner.vue" in vue


class _SiteHandler(http.server.SimpleHTTPRequestHandler):
    """Serves generated/ plus the test API the bindings/form call."""

    posts: list = []

    def log_message(self, *args):  # keep test output clean
        pass

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/stats":
            return self._json({"projects": 42})
        if self.path == "/api/posts":
            return self._json({"posts": [{"title": "Hello", "excerpt": "First post"}]})
        if self.path == "/dashboard":
            self.path = "/dashboard.html"
        if self.path == "/login":
            self.path = "/login.html"
        return super().do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        type(self).posts.append((self.path, payload))
        if self.path == "/api/auth/login":
            return self._json({"token": "test-token", "user": payload.get("email")})
        return self._json({}, status=404)


def test_example_html_serves_and_api_contract_works():
    handler = lambda *a, **kw: _SiteHandler(*a, directory=str(EXAMPLE / "generated"), **kw)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        index = urllib.request.urlopen(base + "/").read().decode()
        assert "Build Anything. Connect Everything." in index
        login = urllib.request.urlopen(base + "/login").read().decode()
        assert 'data-endpoint="/api/auth/login"' in login
        dashboard = urllib.request.urlopen(base + "/dashboard").read().decode()
        assert 'data-bind-repeat="/api/posts"' in dashboard
        app_js = urllib.request.urlopen(base + "/app.js").read().decode()
        assert "spanstack_token" in app_js
        # The endpoints the generated JS calls behave as documented.
        stats = json.loads(urllib.request.urlopen(base + "/api/stats").read())
        assert stats == {"projects": 42}
        posts = json.loads(urllib.request.urlopen(base + "/api/posts").read())
        assert posts["posts"][0]["title"] == "Hello"
        request = urllib.request.Request(
            base + "/api/auth/login",
            data=json.dumps({"email": "a@b.example", "password": "secret"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        response = json.loads(urllib.request.urlopen(request).read())
        assert response["token"] == "test-token"
        assert _SiteHandler.posts[-1][1]["email"] == "a@b.example"
    finally:
        server.shutdown()
        server.server_close()
