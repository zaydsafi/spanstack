"""Allowlisted helper calls, ``include ... with`` and components."""

from types import SimpleNamespace

import pytest
from spanstack_templates import (
    Environment,
    Markup,
    Template,
    TemplateNotFound,
    TemplateRenderError,
    TemplateSyntaxError,
)


def fake_url(name, **params):
    path = "/" + name.replace(".", "/")
    if "id" in params:
        path += f"/{params['id']}"
    return path


def make_env(templates=None, **kwargs):
    kwargs.setdefault("callable_names", {"url"})
    return Environment(templates or {}, **kwargs)


# ---------------------------------------------------------------------------
# Allowlisted helper calls
# ---------------------------------------------------------------------------


def test_helper_positional_and_kwargs():
    env = make_env()
    template = env.from_string("{{ url('posts.show', id=post.id) }}")
    assert template.render(url=fake_url, post={"id": 7}) == "/posts/show/7"
    template = env.from_string("{{ url('posts.index') }} {{ url(name, id=1 + 2) }}")
    assert template.render(url=fake_url, name="posts.show") == "/posts/index /posts/show/3"


def test_helper_no_args_nested_and_in_statements():
    env = Environment(callable_names={"url", "csrf", "upper_of"})
    source = (
        "{% set link = url('home') %}"
        "{% if csrf() %}token{% endif %} {{ link }} {{ upper_of(url('a.b')) }}"
    )
    rendered = env.from_string(source).render(
        url=fake_url, csrf=lambda: "tok", upper_of=lambda value: value.upper()
    )
    assert rendered == "token /home /A/B"


def test_helper_kwargs_trailing_comma_and_comparison_arg():
    env = Environment(callable_names={"check"})
    template = env.from_string("{{ check(a == 1, b=2,) }}")
    assert template.render(check=lambda flag, b=0: f"{flag}-{b}", a=1) == "True-2"
    # '==' still lexes as comparison, never as two '=' tokens.
    assert env.from_string("{{ a == 1 }} {{ a >= 1 }} {{ a != 2 }}").render(a=1) == (
        "True True True"
    )


def test_helper_result_autoescaped_unless_markup():
    env = Environment(callable_names={"raw", "safe_html", "nothing", "number"})
    template = env.from_string("{{ raw() }}|{{ safe_html() }}|{{ nothing() }}|{{ number() }}")
    rendered = template.render(
        raw=lambda: "<b>x</b>",
        safe_html=lambda: Markup("<b>x</b>"),
        nothing=lambda: None,
        number=lambda: 42,
    )
    assert rendered == "&lt;b&gt;x&lt;/b&gt;|<b>x</b>||42"
    # Filters still apply after a call.
    assert env.from_string("{{ raw()|upper }}").render(raw=lambda: "ab") == "AB"


def test_helper_missing_or_non_callable_is_render_error():
    env = make_env()
    template = env.from_string("{{ url('home') }}")
    with pytest.raises(TemplateRenderError, match="not available"):
        template.render()
    with pytest.raises(TemplateRenderError, match="not callable"):
        template.render(url="/home")
    with pytest.raises(TemplateRenderError, match="not callable"):
        template.render(url=None)


def test_helper_exception_and_wrong_arity_are_render_errors():
    env = make_env()
    with pytest.raises(TemplateRenderError, match="call to 'url' failed: boom"):
        env.from_string("{{ url('home') }}").render(
            url=lambda name: (_ for _ in ()).throw(ValueError("boom"))
        )
    with pytest.raises(TemplateRenderError, match="call to 'url' failed"):
        env.from_string("{{ url() }}").render(url=fake_url)


def test_calls_not_allowlisted_are_syntax_errors():
    # No callable_names at all: unchanged historical behaviour.
    with pytest.raises(TemplateSyntaxError, match="calling 'url' is not allowed"):
        Template("{{ url('home') }}")
    # Allowlisted elsewhere does not help a different name.
    env = make_env()
    with pytest.raises(TemplateSyntaxError, match="calling 'evil' is not allowed"):
        env.from_string("{{ evil() }}")
    with pytest.raises(TemplateSyntaxError):
        env.from_string("{{ (evil)() }}")


def test_attribute_index_and_chained_calls_forbidden():
    env = make_env()
    for source in (
        "{{ post.delete() }}",
        "{{ url.upper() }}",
        "{{ helpers['url']() }}",
        "{{ url('home')() }}",
        "{{ 'x'() }}",
        "{{ (post.title|upper)() }}",
    ):
        with pytest.raises(TemplateSyntaxError, match="calling values is not allowed"):
            env.from_string(source)


def test_call_argument_syntax_errors():
    env = make_env()
    for source in (
        "{{ url('home', id=1, 'extra') }}",  # positional after keyword
        "{{ url('home', id=1, id=2) }}",  # duplicate keyword
        "{{ url('home', id=) }}",
        "{{ url('home' }}",
        "{{ a = 1 }}",  # assignment is not an expression
        "{{ super(1) }}",  # super() still takes no arguments
    ):
        with pytest.raises(TemplateSyntaxError):
            env.from_string(source)


def test_callable_names_validation_and_forms():
    assert Environment(callable_names="url").callable_names == frozenset({"url"})
    assert Environment(callable_names=["url", "csrf"]).callable_names == {"url", "csrf"}
    assert Environment().callable_names == frozenset()
    for bad in ({"not valid"}, {"if"}, {"true"}, {123}, {"a-b"}):
        with pytest.raises(ValueError, match="invalid callable name"):
            Environment(callable_names=bad)


def test_template_level_callable_names_and_override():
    template = Template("{{ url('home') }}", callable_names={"url"})
    assert template.render(url=fake_url) == "/home"
    # An explicit empty allowlist overrides the environment's.
    env = make_env()
    with pytest.raises(TemplateSyntaxError):
        Template("{{ url('home') }}", environment=env, callable_names=set())
    # from_string / get_template inherit the environment allowlist.
    env = make_env({"page": "{{ url('home') }}"})
    assert env.render("page", url=fake_url) == "/home"
    assert env.from_string("{{ url('home') }}").render(url=fake_url) == "/home"


def test_super_still_works_alongside_helpers():
    env = make_env(
        {
            "base": "[{% block body %}base{% endblock %}]",
            "page": "{% extends 'base' %}"
            "{% block body %}{{ super() }} {{ url('home') }}{% endblock %}",
        }
    )
    assert env.render("page", url=fake_url) == "[base /home]"


# ---------------------------------------------------------------------------
# {% include "name" with ... %}
# ---------------------------------------------------------------------------


def test_include_with_kwargs_merged_for_included_only():
    env = make_env(
        {
            "main": "{% include 'part' with a=1, b=2 %}|a={{ a }} b={{ b }}",
            "part": "a={{ a }} b={{ b }} x={{ x }}",
        }
    )
    assert env.render("main", a="outer", x="!") == "a=1 b=2 x=!|a=outer b="


def test_include_with_values_evaluated_in_caller_context():
    env = make_env(
        {
            "main": "{% include 'part' with a=99, b=a, link=url('home') %}",
            "part": "a={{ a }} b={{ b }} link={{ link }}",
        }
    )
    # b sees the caller's a, not the a=99 being passed alongside it.
    assert env.render("main", a="outer", url=fake_url) == "a=99 b=outer link=/home"


def test_include_with_does_not_leak_set_and_supports_expressions():
    env = make_env(
        {
            "main": "{% for i in [1, 2] %}{% include 'part' with n=i * 10 %}{% endfor %}"
            "[{{ leaked }}]",
            "part": "{% set leaked = 'yes' %}{{ n }};",
        }
    )
    assert env.render("main") == "10;20;[]"


def test_include_name_expression_with_kwargs():
    env = make_env(
        {
            "main": "{% include which with a='x,y' %}",
            "part": "got {{ a }}",
        }
    )
    assert env.render("main", which="part") == "got x,y"


def test_include_with_syntax_errors():
    env = make_env({"part": "x"})
    for source in (
        "{% include 'part' with %}",
        "{% include 'part' with a %}",
        "{% include 'part' with a==1 %}",
        "{% include 'part' with a=1, a=2 %}",
        "{% include 'part' a=1 %}",  # 'with' is required
    ):
        with pytest.raises(TemplateSyntaxError):
            env.from_string(source)


# ---------------------------------------------------------------------------
# {% component "name" props %}slot{% endcomponent %}
# ---------------------------------------------------------------------------


def test_component_props_and_slot():
    env = make_env(
        {
            "main": '{% component "alert" type="success" title=post.title %}'
            "inner {{ x }}{% endcomponent %}",
            "alert": '<div class="{{ type }}"><h2>{{ title }}</h2>{{ slot }}</div>',
        }
    )
    rendered = env.render("main", post=SimpleNamespace(title="Hi"), x="there")
    assert rendered == '<div class="success"><h2>Hi</h2>inner there</div>'


def test_component_slot_and_props_escaped_exactly_once():
    env = make_env(
        {
            "main": '{% component "alert" title="<b>prop</b>" %}{{ payload }}{% endcomponent %}',
            "alert": "<h2>{{ title }}</h2>{{ slot }}",
        }
    )
    rendered = env.render("main", payload="<script>x</script>")
    assert rendered == "<h2>&lt;b&gt;prop&lt;/b&gt;</h2>&lt;script&gt;x&lt;/script&gt;"


def test_component_context_visible_props_override_and_do_not_leak():
    env = make_env(
        {
            "main": '{% component "card" title="prop" %}body{% endcomponent %}'
            "|title={{ title }} extra={{ extra }}",
            "card": "{{ title }}/{{ user }}/{{ slot }}{% set extra = 'set-inside' %}",
        }
    )
    rendered = env.render("main", title="outer", user="Ali")
    assert rendered == "prop/Ali/body|title=outer extra="


def test_component_slot_uses_caller_context_and_loop_variable():
    env = make_env(
        {
            "main": "{% for item in items %}"
            '{% component "row" n=loop.index %}{{ item }}{% endcomponent %}'
            "{% endfor %}",
            "row": "{{ n }}:{{ slot }};",
        }
    )
    assert env.render("main", items=["a", "b"]) == "1:a;2:b;"


def test_component_nested_and_helper_calls_inside():
    env = make_env(
        {
            "main": '{% component "outer" %}'
            '{% component "inner" href=url("home") %}deep{% endcomponent %}'
            "{% endcomponent %}",
            "outer": "<section>{{ slot }}</section>",
            "inner": '<a href="{{ href }}">{{ slot }} {{ url("away") }}</a>',
        }
    )
    assert env.render("main", url=fake_url) == ('<section><a href="/home">deep /away</a></section>')


def test_component_name_expression_and_no_props_empty_slot():
    env = make_env(
        {
            "main": "{% component which %}{% endcomponent %}"
            "{% component pick() %}x{% endcomponent %}",
            "alert": "[{{ slot }}]",
        }
    )
    env2 = Environment(env.templates, callable_names={"url", "pick"})
    assert env2.render("main", which="alert", pick=lambda: "alert") == "[][x]"


def test_component_prop_value_forms_and_optional_with():
    env = make_env(
        {
            "main": '{% component "card" with items=[1, 2], link=url("home"), n=-1,'
            ' label="a" if flag else "b" %}s{% endcomponent %}',
            "card": "{{ items|join(',') }} {{ link }} {{ n }} {{ label }} {{ slot }}",
        }
    )
    assert env.render("main", url=fake_url, flag=True) == "1,2 /home -1 a s"


def test_component_slot_wins_over_prop_named_slot():
    env = make_env(
        {
            "main": '{% component "card" slot="prop" %}real{% endcomponent %}',
            "card": "{{ slot }}",
        }
    )
    assert env.render("main", slot="outer") == "real"


def test_component_template_can_extend_and_include():
    env = make_env(
        {
            "main": '{% component "card" title="T" %}body{% endcomponent %}',
            "layout": "<div>{% block content %}{% endblock %}</div>",
            "card": "{% extends 'layout' %}{% block content %}{{ title }}:{{ slot }}{% endblock %}",
        }
    )
    assert env.render("main") == "<div>T:body</div>"


def test_component_errors():
    env = make_env({"main": '{% component "missing" %}x{% endcomponent %}'})
    with pytest.raises(TemplateNotFound):
        env.render("main")
    with pytest.raises(TemplateRenderError, match="component requires an Environment"):
        Template('{% component "alert" %}x{% endcomponent %}').render()
    with pytest.raises(TemplateRenderError, match="component name must be a string"):
        make_env({"main": "{% component 42 %}x{% endcomponent %}"}).render("main")


def test_component_syntax_errors():
    env = make_env({"alert": "x"})
    for source in (
        '{% component "alert" %}never closed',
        "{% endcomponent %}",
        '{% component "alert" type %}x{% endcomponent %}',
        '{% component "alert" type="a" type="b" %}x{% endcomponent %}',
        "{% component %}x{% endcomponent %}",
    ):
        with pytest.raises(TemplateSyntaxError):
            env.from_string(source)


def test_component_recursion_is_depth_guarded():
    env = make_env(
        {
            "main": '{% component "loop" %}x{% endcomponent %}',
            "loop": '{% component "loop" %}{{ slot }}{% endcomponent %}',
        }
    )
    with pytest.raises(TemplateRenderError, match="recursion limit"):
        env.render("main")
