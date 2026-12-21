import os
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from spanstack_templates import (
    Environment,
    Markup,
    Template,
    TemplateNotFound,
    TemplateRenderError,
    TemplateSyntaxError,
    escape,
)


def render(source, **context):
    return Template(source).render(context)


def test_variables_dot_and_index_access():
    context = {"user": {"name": "Ali", "tags": ["a", "b"]}, "obj": SimpleNamespace(city="Kabul")}
    rendered = render("{{ user.name }} {{ user['tags'][1] }} {{ obj.city }}", **context)
    assert rendered == "Ali b Kabul"
    assert render("{{ user.tags.0 }}", **context) == "a"


def test_literals_and_arithmetic():
    assert render("{{ 1 + 2 * 3 }} {{ (1 + 2) * 3 }} {{ 7 % 3 }} {{ 7 / 2 }}") == "7 9 1 3.5"
    assert render("{{ 'a' + 'b' }} {{ -5 }} {{ true }} {{ none }}x") == "ab -5 True x"


def test_comparisons_logic_and_ternary():
    assert render("{{ 'yes' if age >= 18 else 'no' }}", age=20) == "yes"
    assert render("{% if a and not b %}ok{% endif %}", a=1, b=0) == "ok"
    assert render("{% if 'x' in items %}found{% endif %}", items=["x"]) == "found"
    assert render("{% if 'y' not in items %}missing{% endif %}", items=["x"]) == "missing"
    assert render("{{ a or 'fallback' }}", a="") == "fallback"


def test_undefined_is_empty_and_falsy():
    assert render("[{{ missing }}][{{ missing.deep.attr }}][{{ missing['k'] }}]") == "[][][]"
    assert render("{% if missing %}yes{% else %}no{% endif %}") == "no"
    assert render("{{ missing|default('dflt') }} {{ missing|length }}") == "dflt 0"


def test_private_attribute_access_blocked():
    assert render("[{{ x.__class__ }}][{{ x._secret }}]", x={"_secret": "s"}) == "[][]"
    obj = SimpleNamespace(name="Ali", _token="t")
    assert render("{{ obj.name }}[{{ obj._token }}]", obj=obj) == "Ali[]"


def test_autoescape_xss_and_safe_filter():
    assert render("{{ payload }}", payload="<script>alert(1)</script>") == (
        "&lt;script&gt;alert(1)&lt;/script&gt;"
    )
    assert render('{{ "<b>" }}') == "&lt;b&gt;"
    assert render("{{ payload|safe }}", payload="<b>bold</b>") == "<b>bold</b>"
    assert render("{{ payload }}", payload=Markup("<i>x</i>")) == "<i>x</i>"
    assert render("{{ q }}", q="a\"b'c&d") == "a&quot;b&#x27;c&amp;d"


def test_autoescape_off_and_escape_filter():
    template = Template("{{ payload }} {{ payload|escape }}", autoescape=False)
    assert template.render(payload="<b>") == "<b> &lt;b&gt;"
    assert str(escape("<b>")) == "&lt;b&gt;"


def test_string_filters():
    assert render("{{ 'hello world'|upper }}") == "HELLO WORLD"
    assert render("{{ 'HELLO'|lower }} {{ 'hello world'|title }}") == "hello Hello World"
    assert render("{{ 'hELLO'|capitalize }} {{ '  x  '|trim }}") == "Hello x"
    assert render("{{ 'aaa'|replace('a', 'b') }} {{ 'abcdef'|truncate(5) }}") == "bbb ab..."
    assert render("{{ 'a b&c'|urlencode }}") == "a+b%26c"


def test_collection_and_number_filters():
    assert render("{{ items|length }} {{ items|join(', ') }}", items=[1, 2, 3]) == "3 1, 2, 3"
    assert render("{{ items|first }} {{ items|last }}", items=[5, 6, 7]) == "5 7"
    assert render("{{ items|reverse|join('-') }}", items=[1, 2, 3]) == "3-2-1"
    assert render("{{ items|sort|join(',') }}", items=[3, 1, 2]) == "1,2,3"
    assert render("{{ 3.14159|round(2) }} {{ 'abc'|count }}") == "3.14 3"
    assert render("{{ ''|default('empty', true) }} {{ 'x'|d('empty') }}") == "empty x"


def test_date_filter():
    assert render("{{ d|date('%d/%m/%Y') }}", d=date(2026, 12, 21)) == "21/12/2026"
    assert render("{{ d|date }}", d=datetime(2026, 1, 2, 3, 4)) == "2026-01-02"
    assert render("{{ d|date('%Y') }}", d="2026-06-15") == "2026"
    assert render("[{{ missing|date }}]") == "[]"


def test_if_elif_else():
    template = Template("{% if n > 10 %}big{% elif n > 5 %}medium{% else %}small{% endif %}")
    assert template.render(n=20) == "big"
    assert template.render(n=7) == "medium"
    assert template.render(n=1) == "small"


def test_for_loop_and_loop_variables():
    source = (
        "{% for u in users %}{{ loop.index }}/{{ loop.length }}:{{ u }}"
        "{% if loop.first %}*{% endif %}{% if loop.last %}#{% endif %};{% endfor %}"
    )
    assert render(source, users=["a", "b", "c"]) == "1/3:a*;2/3:b;3/3:c#;"
    assert render("{% for x in xs %}{{ loop.index0 }}{% endfor %}", xs=[9, 9]) == "01"


def test_for_else_and_unpacking_and_nested_loops():
    assert render("{% for x in xs %}{{ x }}{% else %}empty{% endfor %}", xs=[]) == "empty"
    assert render("{% for x in missing %}{{ x }}{% else %}empty{% endfor %}") == "empty"
    pairs = [("a", 1), ("b", 2)]
    assert render("{% for k, v in pairs %}{{ k }}={{ v }};{% endfor %}", pairs=pairs) == "a=1;b=2;"
    nested = "{% for row in grid %}{% for cell in row %}{{ loop.index }}{% endfor %}|{% endfor %}"
    assert render(nested, grid=[[1, 2], [3]]) == "12|1|"


def test_comments_and_whitespace_control():
    assert render("a{# hidden {{ x }} #}b") == "ab"
    assert render("a  \n  {{- 'x' -}}  \n  b") == "axb"
    assert render("a\n{%- if true %}x{% endif -%}\nb") == "axb"
    assert render("a {#- note -#} b") == "ab"


def test_set_tag():
    assert render("{% set total = price * qty %}{{ total }}", price=3, qty=4) == "12"


def test_include():
    env = Environment({"main": "A{% include 'part' %}C", "part": "B{{ x }}"})
    assert env.render("main", x="!") == "AB!C"
    with pytest.raises(TemplateNotFound):
        env.render("nope")
    with pytest.raises(TemplateRenderError):
        Template("{% include 'part' %}").render()


def test_extends_block_and_super():
    env = Environment(
        {
            "base": "<title>{% block title %}Base{% endblock %}</title>"
            "<body>{% block body %}default{% endblock %}</body>",
            "page": "{% extends 'base' %}"
            "{% block title %}{{ super() }} - Page{% endblock %}"
            "{% block body %}Hello {{ name }}{% endblock %}",
            "plain": "{% extends 'base' %}",
        }
    )
    assert env.render("page", name="Ali") == ("<title>Base - Page</title><body>Hello Ali</body>")
    assert env.render("plain") == "<title>Base</title><body>default</body>"


def test_multi_level_inheritance_super_chain():
    env = Environment(
        {
            "base": "[{% block x %}base{% endblock %}]",
            "mid": "{% extends 'base' %}{% block x %}mid({{ super() }}){% endblock %}",
            "leaf": "{% extends 'mid' %}{% block x %}leaf({{ super() }}){% endblock %}",
        }
    )
    assert env.render("leaf") == "[leaf(mid(base))]"
    assert env.render("mid") == "[mid(base)]"


def test_environment_from_string_and_context_merge():
    env = Environment(autoescape=False)
    template = env.from_string("{{ a }}-{{ b }}")
    assert template.render({"a": 1}, b=2) == "1-2"
    assert env.from_string("{{ '<x>' }}").render() == "<x>"


def test_custom_filter():
    env = Environment(filters={"shout": lambda v: str(v).upper() + "!"})
    assert env.from_string("{{ 'hi'|shout }}").render() == "HI!"


def test_syntax_errors_have_line_numbers():
    with pytest.raises(TemplateSyntaxError) as excinfo:
        Template("line1\nline2 {{ x ")
    assert excinfo.value.line == 2
    with pytest.raises(TemplateSyntaxError) as excinfo:
        Template("{% if x %}never closed")
    assert excinfo.value.line == 1
    with pytest.raises(TemplateSyntaxError) as excinfo:
        Template("ok\n{% frobnicate %}")
    assert excinfo.value.line == 2
    with pytest.raises(TemplateSyntaxError) as excinfo:
        Template("{{ x|nosuchfilter }}")
    assert "nosuchfilter" in str(excinfo.value)
    with pytest.raises(TemplateSyntaxError):
        Template("{% endif %}")
    with pytest.raises(TemplateSyntaxError):
        Template("{% block a %}x{% endblock b %}")
    with pytest.raises(TemplateSyntaxError):
        Template("text {% extends 'base' %}")


def test_render_errors():
    with pytest.raises(TemplateRenderError):
        render("{{ 1 / 0 }}")
    with pytest.raises(TemplateRenderError):
        render("{% for x in n %}{{ x }}{% endfor %}", n=5)
    with pytest.raises(TemplateSyntaxError):
        Template("{{ x() }}")  # only super() may be called


def test_file_loader_and_mtime_cache_invalidation(tmp_path):
    path = tmp_path / "hello.html"
    path.write_text("Hello {{ name }}", encoding="utf-8")
    env = Environment(directory=tmp_path)
    assert env.render("hello.html", name="Ali") == "Hello Ali"
    assert env.get_template("hello.html") is env.get_template("hello.html")

    path.write_text("Bye {{ name }}", encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert env.render("hello.html", name="Ali") == "Bye Ali"


def test_file_loader_subdirectory_and_dict_precedence(tmp_path):
    sub = tmp_path / "emails"
    sub.mkdir()
    (sub / "welcome.html").write_text("file", encoding="utf-8")
    env = Environment({"emails/welcome.html": "dict"}, directory=tmp_path)
    assert env.render("emails/welcome.html") == "dict"
    env_files_only = Environment(directory=tmp_path)
    assert env_files_only.render("emails/welcome.html") == "file"


def test_path_traversal_protection(tmp_path):
    (tmp_path / "ok.html").write_text("ok", encoding="utf-8")
    outside = tmp_path.parent / "secret.html"
    outside.write_text("secret", encoding="utf-8")
    env = Environment(directory=tmp_path)
    for name in ("../secret.html", "../../etc/passwd", "/etc/passwd", "missing.html"):
        with pytest.raises(TemplateNotFound):
            env.get_template(name)
    assert env.render("ok.html") == "ok"


def test_cache_disabled_reloads(tmp_path):
    path = tmp_path / "t.html"
    path.write_text("one", encoding="utf-8")
    env = Environment(directory=tmp_path, cache=False)
    assert env.render("t.html") == "one"
    path.write_text("two", encoding="utf-8")
    assert env.render("t.html") == "two"
