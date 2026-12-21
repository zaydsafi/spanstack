"""Tests for the Spanstack language lexer, parser, AST and diagnostics."""

from __future__ import annotations

import json

import pytest
from spanstack_language.ast_nodes import (
    Assign,
    Await,
    Binary,
    Block,
    Break,
    Call,
    Catch,
    ClassDecl,
    Continue,
    DictLit,
    EnumDecl,
    ExprStmt,
    FieldDecl,
    ForIn,
    FunctionDecl,
    If,
    Import,
    Index,
    InterfaceDecl,
    InterpolatedString,
    Lambda,
    ListLit,
    ListPattern,
    Literal,
    LiteralPattern,
    Match,
    Member,
    Name,
    NamePattern,
    OrPattern,
    Param,
    Program,
    Return,
    Ternary,
    Throw,
    Try,
    TypeExpr,
    Unary,
    VarDecl,
    Visitor,
    While,
    node_to_dict,
    walk,
)
from spanstack_language.diagnostics import Diagnostic, Span, SpanstackSyntaxError
from spanstack_language.lexer import KEYWORDS, Lexer, tokenize
from spanstack_language.parser import Parser, parse

SECTION_3_2 = """
module app
import spanstack.http

class UserController {
    async function index() -> Response {
        users = await User.all()
        return Response.json({"success": true, "data": users})
    }

    async function show(id: Int) -> Response {
        user = await User.find(id)
        if user == null {
            return Response.notFound()
        }
        return Response.json(user)
    }
}
"""


def first(source: str):
    """Parse source and return the first top-level body node."""
    return parse(source).body[0]


def expr(source: str):
    """Parse a bare expression via an assignment wrapper."""
    node = first(f"result = {source}")
    assert isinstance(node, Assign)
    return node.value


def shape(node):
    """Compact nested-tuple view of an expression tree for precedence tests."""
    if isinstance(node, Binary):
        return (node.op, shape(node.left), shape(node.right))
    if isinstance(node, Unary):
        return (node.op, shape(node.operand))
    if isinstance(node, Ternary):
        return ("?:", shape(node.cond), shape(node.then_expr), shape(node.else_expr))
    if isinstance(node, Name):
        return node.id
    if isinstance(node, Literal):
        return node.value
    raise AssertionError(f"unexpected node {node!r}")


def token_types(source: str) -> list[tuple[str, object]]:
    return [(t.type, t.value) for t in tokenize(source) if t.type != "EOF"]


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------


def test_diagnostic_render_has_header_excerpt_caret_and_hint():
    source = "let x = 1\nreturn Response.json(user;\n"
    diag = Diagnostic(
        "error",
        "SS2001",
        "expected ')' but found ';'",
        Span("app.spans", 2, 26, 2, 27),
        "check for a missing closing bracket",
    )
    rendered = diag.render(source)
    lines = rendered.splitlines()
    assert lines[0] == "app.spans:2:26: error SS2001: expected ')' but found ';'"
    assert lines[1] == "return Response.json(user;"
    assert lines[2] == " " * 25 + "^"
    assert lines[3] == "  hint: check for a missing closing bracket"


def test_diagnostic_render_multichar_span_and_no_span():
    diag = Diagnostic("error", "SS1004", "bad", Span("f", 1, 5, 1, 9))
    assert diag.render("let @@@@ x").splitlines()[2] == "    ^^^^"
    bare = Diagnostic("warning", "SS2012", "careful", None, "a hint")
    assert bare.render("anything") == "warning SS2012: careful\n  hint: a hint"
    assert bare.to_dict() == {
        "severity": "warning",
        "code": "SS2012",
        "message": "careful",
        "span": None,
        "hint": "a hint",
    }


def test_syntax_error_carries_diagnostics_and_renders_source():
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse("let = 3", "bad.spans")
    err = excinfo.value
    assert len(err.diagnostics) == 1
    assert err.diagnostics[0].code == "SS2005"
    assert "bad.spans:1:5" in str(err)
    assert "^" in str(err)


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------


def test_lexer_basic_tokens_and_spans():
    tokens = tokenize("let count = 42")
    assert [(t.type, t.value) for t in tokens] == [
        ("KEYWORD", "let"),
        ("IDENT", "count"),
        ("=", "="),
        ("INT", 42),
        ("EOF", None),
    ]
    count = tokens[1]
    assert (count.span.line, count.span.col, count.span.end_col) == (1, 5, 10)
    second_line = tokenize("x\n  y")[1]
    assert (second_line.span.line, second_line.span.col) == (2, 3)


def test_lexer_keywords_vs_identifiers():
    for word in ("module", "function", "async", "await", "match", "fn", "is", "not"):
        assert word in KEYWORDS
        assert token_types(word) == [("KEYWORD", word)]
    assert token_types("letter functional asyncx") == [
        ("IDENT", "letter"),
        ("IDENT", "functional"),
        ("IDENT", "asyncx"),
    ]


def test_lexer_unicode_identifiers():
    assert token_types("let café = π") == [
        ("KEYWORD", "let"),
        ("IDENT", "café"),
        ("=", "="),
        ("IDENT", "π"),
    ]


def test_lexer_numbers():
    assert token_types("0") == [("INT", 0)]  # number at end of file
    assert token_types("0 42 1_000_000 0xFF 0b1010 0o17") == [
        ("INT", 0),
        ("INT", 42),
        ("INT", 1000000),
        ("INT", 255),
        ("INT", 10),
        ("INT", 15),
    ]
    assert token_types("3.14 1e3 1.5e-2 2_000.5") == [
        ("FLOAT", 3.14),
        ("FLOAT", 1000.0),
        ("FLOAT", 0.015),
        ("FLOAT", 2000.5),
    ]
    # A dot only starts a fraction when a digit follows: range and member.
    assert token_types("1..10") == [("INT", 1), ("..", ".."), ("INT", 10)]


def test_lexer_operators_longest_match():
    assert [t for t, _ in token_types("a?.b ?? c ... d -> e => f ** g // h")] == [
        "IDENT",
        "?.",
        "IDENT",
        "??",
        "IDENT",
        "...",
        "IDENT",
        "->",
        "IDENT",
        "=>",
        "IDENT",
        "**",
        "IDENT",
        "//",
        "IDENT",
    ]
    assert [t for t, _ in token_types("== != <= >= && || += -= *= /= %= @ |")] == [
        "==",
        "!=",
        "<=",
        ">=",
        "&&",
        "||",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "@",
        "|",
    ]


def test_lexer_comments_all_forms():
    source = """
    // line comment
    # hash comment
    /* block
       comment */
    let x = 1 /* inline */ + 2 # trailing hash
    let y = 3 // trailing prose comment here
    """
    assert token_types(source) == [
        ("KEYWORD", "let"),
        ("IDENT", "x"),
        ("=", "="),
        ("INT", 1),
        ("+", "+"),
        ("INT", 2),
        ("KEYWORD", "let"),
        ("IDENT", "y"),
        ("=", "="),
        ("INT", 3),
    ]


def test_lexer_floor_division_vs_comment():
    # After a value, `//` followed by an operand divides...
    assert ("//", "//") in token_types("let q = 7 // 2")
    assert ("//", "//") in token_types("let q = a // b")
    assert ("//", "//") in token_types("let q = a // b.c")
    # ...but prose after `//` is a comment, and so is a leading `//`.
    assert ("//", "//") not in token_types("x = 1 // set x to one")
    assert ("//", "//") not in token_types("// just a note\nx = 1")


def test_lexer_strings_and_escapes():
    assert token_types(r"'it\'s \n\t\\'") == [("STRING", "it's \n\t\\")]
    assert token_types(r'"a\"b \{not interp\} A"') == [("STRING", 'a"b {not interp} A')]
    assert token_types(r"'\u{1F600}'") == [("STRING", "\U0001f600")]
    # Single-quoted strings never interpolate.
    assert token_types("'{name}'") == [("STRING", "{name}")]
    # Plain double-quoted strings are plain str values.
    assert token_types('"plain"') == [("STRING", "plain")]


def test_lexer_string_interpolation_parts():
    tokens = tokenize('"hi {user.name}, total {a + b}!"')
    value = tokens[0].value
    assert isinstance(value, list)
    assert value[0] == "hi "
    assert value[1][0] == "expr" and value[1][1] == "user.name"
    assert value[2] == ", total "
    assert value[3][0] == "expr" and value[3][1] == "a + b"
    assert value[4] == "!"
    # The expr span points at the expression inside the original source.
    span = value[1][2]
    assert (span.line, span.col, span.end_col) == (1, 6, 15)


def test_lexer_interpolation_nested_braces_and_strings():
    tokens = tokenize('"x { {"k": f(\'}\')} } y"')
    parts = tokens[0].value
    assert parts[0] == "x "
    assert parts[1][1] == " {\"k\": f('}')} "
    assert parts[2] == " y"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ('"unterminated', "SS1001"),
        ("'unterminated", "SS1001"),
        ("/* unterminated", "SS1002"),
        (r"'\q'", "SS1003"),
        ("let x = $", "SS1004"),
        ("let x = 123abc", "SS1005"),
        ("let x = 0x", "SS1005"),
        ('"empty {} interp"', "SS1006"),
        (r"'\u12'", "SS1007"),
        (r"'\u{110000}'", "SS1007"),
    ],
)
def test_lexer_errors(source, code):
    lexer = Lexer(source)
    tokens = lexer.tokenize()
    assert tokens[-1].type == "EOF"  # lexing always completes
    assert code in [d.code for d in lexer.diagnostics]
    assert all(d.span is not None and d.hint for d in lexer.diagnostics)
    with pytest.raises(SpanstackSyntaxError):
        tokenize(source)


def test_lexer_bad_char_hint():
    lexer = Lexer("a & b")
    lexer.tokenize()
    assert lexer.diagnostics[0].code == "SS1004"
    assert "&&" in (lexer.diagnostics[0].hint or "")


# ---------------------------------------------------------------------------
# AST contract
# ---------------------------------------------------------------------------


def test_ast_positional_construction_and_defaults():
    func = FunctionDecl("greet", [Param("name", TypeExpr("String"))], None, Block([]))
    assert func.is_async is False
    assert func.decorators == []
    assert func.visibility == "public"
    assert func.is_static is False
    assert func.span is None

    cls = ClassDecl("User", ["Base"], ["Serializable"], [])
    assert cls.kind == "class" and cls.decorators == []

    imp = Import("spanstack.http")
    assert imp.alias is None and imp.python is False and imp.names is None
    assert Param("args", None, None, True).variadic is True
    assert TypeExpr("Int", [], True).optional is True
    assert Catch("e", "Error", Block([])).name == "e"
    assert Lambda([Param("x")], Name("x")).is_async is False
    assert VarDecl("x").kind == "let"
    assert Assign(Name("x"), Literal(1, "int")).op == "="


def test_ast_span_ignored_by_equality_and_repr():
    plain = Name("users")
    spanned = Name("users", span=Span("f", 1, 1, 1, 6))
    assert plain == spanned
    assert "Span" not in repr(spanned)


def test_node_to_dict_is_json_able():
    program = parse(SECTION_3_2, "app.spans")
    dumped = node_to_dict(program)
    json.dumps(dumped)  # must not raise
    assert dumped["type"] == "Program"
    assert dumped["module"] == "app"
    assert dumped["imports"][0]["path"] == "spanstack.http"
    controller = dumped["body"][0]
    assert controller["type"] == "ClassDecl"
    assert controller["name"] == "UserController"
    index = controller["members"][0]
    assert index["is_async"] is True
    assert index["return_type"]["name"] == "Response"
    assert index["span"]["file"] == "app.spans"


def test_walk_and_visitor():
    program = parse("let x = 1 + 2\nprint(x)")
    types = [type(node).__name__ for node in walk(program)]
    assert types[0] == "Program"
    assert "Binary" in types and types.count("Name") == 2

    class NameCollector(Visitor):
        def __init__(self):
            self.names: list[str] = []

        def visit_Name(self, node):
            self.names.append(node.id)

    collector = NameCollector()
    collector.visit(program)
    # VarDecl.name is a plain string; `print` and the argument are Names.
    assert collector.names == ["print", "x"]


# ---------------------------------------------------------------------------
# Parser: the brief's example and a representative program
# ---------------------------------------------------------------------------


def test_section_3_2_example():
    program = parse(SECTION_3_2, "app.spans")
    assert isinstance(program, Program)
    assert program.module == "app"
    assert program.imports == [Import("spanstack.http", None, False, None)]
    assert len(program.body) == 1

    controller = program.body[0]
    assert isinstance(controller, ClassDecl)
    assert controller.name == "UserController"
    assert controller.kind == "class"
    assert [m.name for m in controller.members] == ["index", "show"]

    index, show = controller.members
    assert index.is_async and index.params == []
    assert index.return_type == TypeExpr("Response")
    assign, ret = index.body.statements
    assert isinstance(assign, Assign) and assign.target == Name("users")
    assert isinstance(assign.value, Await)
    assert assign.value.expr.func == Member(Name("User"), "all")
    assert isinstance(ret, Return)
    payload = ret.value.args[0]
    assert isinstance(payload, DictLit)
    assert payload.pairs[0] == (Literal("success", "string"), Literal(True, "bool"))
    assert payload.pairs[1] == (Literal("data", "string"), Name("users"))

    assert show.params == [Param("id", TypeExpr("Int"))]
    _assign, guard, final = show.body.statements
    assert isinstance(guard, If)
    assert guard.cond == Binary("==", Name("user"), Literal(None, "null"))
    assert isinstance(guard.then_branch.statements[0], Return)
    assert guard.else_branch is None
    assert isinstance(final, Return)


REPRESENTATIVE = """
module shop.orders
import spanstack.http
import python:math as math
from python:datetime import datetime, timedelta as td
from shop.models import Order, Customer as Client

const MAX_ITEMS: Int = 100
let greeting = "welcome {name}!"

@route("/orders")
@auth(role="admin")
class OrderController extends Controller implements Auditable {
    private cache: Dict[String, Order] = {}
    static count: Int = 0

    async function index(limit: Int = 20, ...tags: String) -> Response {
        orders = await Order.all()
        total = 0
        for order in orders {
            if order.total > 0 and order.status is not null {
                total += order.total
            } else if order.flagged {
                continue
            }
        }
        label = match total {
            0 => "empty",
            n if n > 1000 => "big",
            _ => "normal"
        }
        return Response.json({success: true, data: orders, label})
    }
}

interface Repository {
    function find(id: Int) -> Order?
    async function all() -> List[Order];
}

enum Status { Pending, Paid = 2, Shipped; Delivered }

struct Point {
    x: Float
    y: Float
    function norm() -> Float { return math.sqrt(x * x + y * y) }
}

trait Timestamped {
    function createdAt() -> String;
    function label() -> String { return "at {this.createdAt()}" }
}

function main() {
    try {
        run()
    } catch (e: ValueError) {
        log("failed: {e}")
    } catch {
        log("unknown")
    } finally {
        cleanup()
    }
    while pending() { wait() }
    throw new Error("done")
}
"""


def test_representative_program():
    program = parse(REPRESENTATIVE, "orders.spans")
    assert program.module == "shop.orders"
    assert program.imports == [
        Import("spanstack.http", None, False, None),
        Import("math", "math", True, None),
        Import("datetime", None, True, [("datetime", None), ("timedelta", "td")]),
        Import("shop.models", None, False, [("Order", None), ("Customer", "Client")]),
    ]
    kinds = [type(node).__name__ for node in program.body]
    assert kinds == [
        "VarDecl",
        "VarDecl",
        "ClassDecl",
        "InterfaceDecl",
        "EnumDecl",
        "ClassDecl",
        "ClassDecl",
        "FunctionDecl",
    ]
    controller = program.body[2]
    assert controller.bases == ["Controller"]
    assert controller.interfaces == ["Auditable"]
    assert len(controller.decorators) == 2
    assert isinstance(controller.decorators[0], Call)
    assert controller.decorators[0].args == [Literal("/orders", "string")]
    assert controller.decorators[1].kwargs == [("role", Literal("admin", "string"))]

    cache, count, index = controller.members
    assert isinstance(cache, FieldDecl) and cache.visibility == "private"
    assert cache.type == TypeExpr("Dict", [TypeExpr("String"), TypeExpr("Order")])
    assert isinstance(count, FieldDecl) and count.is_static
    assert index.params[0].default == Literal(20, "int")
    assert index.params[1].variadic is True

    assert program.body[5].kind == "struct"
    assert program.body[6].kind == "trait"
    # Every node in the tree carries a span into the file.
    assert all(node.span is not None for node in walk(program))
    json.dumps(node_to_dict(program))


# ---------------------------------------------------------------------------
# Parser: declarations
# ---------------------------------------------------------------------------


def test_imports_all_forms():
    program = parse(
        """
        import spanstack.http
        import a.b.c as abc
        import python:math
        import python:os.path as osp
        from a.b import X, Y as Z
        from python:math import sqrt as s, pi
        """
    )
    assert program.imports == [
        Import("spanstack.http", None, False, None),
        Import("a.b.c", "abc", False, None),
        Import("math", None, True, None),
        Import("os.path", "osp", True, None),
        Import("a.b", None, False, [("X", None), ("Y", "Z")]),
        Import("math", None, True, [("sqrt", "s"), ("pi", None)]),
    ]
    assert program.body == []


def test_module_optional_and_must_be_first():
    assert parse("let x = 1").module is None
    assert parse("module a.b.c\nlet x = 1").module == "a.b.c"
    with pytest.raises(SpanstackSyntaxError):
        parse("let x = 1\nmodule late")


def test_function_params_defaults_variadic_and_types():
    func = first(
        "function greet(name: String, punct: String = '!', ...rest: Int) -> String { return name }"
    )
    assert func.params[0] == Param("name", TypeExpr("String"))
    assert func.params[1].default == Literal("!", "string")
    assert func.params[2].variadic is True
    assert func.return_type == TypeExpr("String")
    # name... spelling is also accepted.
    other = first("function f(args...) { return args }")
    assert other.params[0].variadic is True


def test_class_members_visibility_static_shorthand_init():
    cls = first(
        """
        class User {
            public name: String = "anon"
            private static registry: List[User] = []
            age = 0
            function init(name: String) { this.name = name }
            greet() -> String { return "hi {this.name}" }
            private static function create() -> User { return new User() }
            async fetch() { return await load() }
        }
        """
    )
    name, registry, age, init, greet, create, fetch = cls.members
    assert (name.visibility, name.type) == ("public", TypeExpr("String"))
    assert registry.visibility == "private" and registry.is_static
    assert age.type is None and age.default == Literal(0, "int")
    assert init.name == "init"
    assert greet.return_type == TypeExpr("String")
    assert create.visibility == "private" and create.is_static
    assert fetch.is_async is True


def test_interface_enum_struct_trait():
    iface = first(
        """
        interface Repo extends Readable, Writable {
            function find(id: Int) -> User?;
            async function all() -> List[User]
            count() -> Int;
        }
        """
    )
    assert isinstance(iface, InterfaceDecl)
    assert iface.extends == ["Readable", "Writable"]
    assert [m.name for m in iface.methods] == ["find", "all", "count"]
    assert all(m.body is None for m in iface.methods)
    assert iface.methods[0].return_type.optional is True
    assert iface.methods[1].is_async is True

    enum = first("enum Color { Red, Green = 2, Blue; Yellow\nPurple = 9 }")
    assert isinstance(enum, EnumDecl)
    assert enum.variants == [
        ("Red", None),
        ("Green", Literal(2, "int")),
        ("Blue", None),
        ("Yellow", None),
        ("Purple", Literal(9, "int")),
    ]

    struct = first("struct Point { x: Float\ny: Float }")
    assert struct.kind == "struct"
    assert [m.name for m in struct.members] == ["x", "y"]

    trait = first(
        "trait Greet { function greet() -> String; function hi() -> String { return 'hi' } }"
    )
    assert trait.kind == "trait"
    assert trait.members[0].body is None
    assert trait.members[1].body is not None


def test_decorators_on_declarations():
    func = first("@cache(ttl=60)\n@spanstack.auth.require\nfunction f() { return 1 }")
    assert isinstance(func.decorators[0], Call)
    assert func.decorators[0].kwargs == [("ttl", Literal(60, "int"))]
    assert func.decorators[1] == Member(Member(Name("spanstack"), "auth"), "require")

    enum = first("@serializable\nenum E { A }")
    assert enum.decorators == [Name("serializable")]
    iface = first("@contract\ninterface I { function f(); }")
    assert iface.decorators == [Name("contract")]


def test_type_expressions():
    decl = first("let a: Dict[String, List[Int?]] = {}")
    assert decl.type == TypeExpr(
        "Dict",
        [TypeExpr("String"), TypeExpr("List", [TypeExpr("Int", [], True)])],
    )
    assert first("let b: spanstack.http.Response? = null").type == TypeExpr(
        "spanstack.http.Response", [], True
    )
    assert first("let c: Int[] = []").type == TypeExpr("List", [TypeExpr("Int")])
    assert first("let d: List<Int> = []").type == TypeExpr("List", [TypeExpr("Int")])


# ---------------------------------------------------------------------------
# Parser: statements
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["let", "var", "const"])
def test_var_decl_kinds(kind):
    decl = first(f"{kind} x: Int = 1")
    assert decl == VarDecl("x", TypeExpr("Int"), Literal(1, "int"), kind)
    assert first(f"{kind} y").initializer is None


def test_bare_typed_declaration_is_let():
    assert first("count: Int = 0") == VarDecl("count", TypeExpr("Int"), Literal(0, "int"), "let")


def test_if_else_if_else_and_optional_parens():
    node = first("if x > 0 { a() } else if x == 0 { b() } else { c() }")
    assert isinstance(node, If)
    assert isinstance(node.else_branch, If)
    assert isinstance(node.else_branch.else_branch, Block)
    paren = first("if (x > 0) { a() }")
    assert paren.cond == Binary(">", Name("x"), Literal(0, "int"))
    assert paren.else_branch is None


def test_while_for_break_continue():
    loop = first("while x > 0 { x -= 1\nif x == 5 { break } else { continue } }")
    assert isinstance(loop, While)
    inner_if = loop.body.statements[1]
    assert isinstance(inner_if.then_branch.statements[0], Break)
    assert isinstance(inner_if.else_branch.statements[0], Continue)

    for_in = first("for item in items { print(item) }")
    assert isinstance(for_in, ForIn) and for_in.var == "item"
    assert for_in.iterable == Name("items")
    ranged = first("for (i in 1..10) { print(i) }")
    assert ranged.iterable == Binary("..", Literal(1, "int"), Literal(10, "int"))


def test_return_value_must_start_on_same_line():
    program = parse("function f() {\n    return\n    x = 1\n}")
    statements = program.body[0].body.statements
    assert statements[0] == Return(None)
    assert isinstance(statements[1], Assign)
    assert first("function f() { return 42 }").body.statements[0] == Return(Literal(42, "int"))


def test_try_catch_finally_variants():
    node = first(
        "try { risky() } catch (e: ValueError) { a() }"
        " catch other { b() } catch { c() } finally { d() }"
    )
    assert isinstance(node, Try)
    assert [(c.name, c.type_name) for c in node.catches] == [
        ("e", "ValueError"),
        ("other", None),
        (None, None),
    ]
    assert node.finally_body is not None
    bare_finally = first("try { a() } finally { b() }")
    assert bare_finally.catches == [] and bare_finally.finally_body is not None
    with pytest.raises(SpanstackSyntaxError):
        parse("try { a() }")


def test_throw_and_expression_statements():
    thrown = first("throw new Error('boom')")
    assert isinstance(thrown, Throw)
    assert isinstance(thrown.expr, Call) and thrown.expr.func == Name("Error")
    stmt = first("print('hi')")
    assert isinstance(stmt, ExprStmt)
    # Assignments are statements directly, never wrapped in ExprStmt.
    assert isinstance(first("x = 1"), Assign)
    assert isinstance(first("obj.field += 1"), Assign)


def test_semicolons_optional_and_mixed():
    program = parse("let a = 1; let b = 2\nlet c = 3;;\nprint(a); print(b)\n")
    assert len(program.body) == 5


def test_block_as_statement_and_nested_function():
    program = parse("function outer() { function inner() { return 1 }\n{ let x = 2 } }")
    inner, block = program.body[0].body.statements
    assert isinstance(inner, FunctionDecl)
    assert isinstance(block, Block)


# ---------------------------------------------------------------------------
# Parser: expressions
# ---------------------------------------------------------------------------


def test_literals():
    assert expr("42") == Literal(42, "int")
    assert expr("3.5") == Literal(3.5, "float")
    assert expr("'text'") == Literal("text", "string")
    assert expr("true") == Literal(True, "bool")
    assert expr("false") == Literal(False, "bool")
    assert expr("null") == Literal(None, "null")
    assert expr("[1, 'a', true]") == ListLit(
        [Literal(1, "int"), Literal("a", "string"), Literal(True, "bool")]
    )
    assert expr("[]") == ListLit([])
    assert expr("{}") == DictLit([])


def test_dict_literal_key_forms():
    node = expr("{success: true, 'data': [1], count, 7: 'seven'}")
    assert node.pairs[0] == (Literal("success", "string"), Literal(True, "bool"))
    assert node.pairs[1][0] == Literal("data", "string")
    assert node.pairs[2] == (Literal("count", "string"), Name("count"))
    assert node.pairs[3] == (Literal(7, "int"), Literal("seven", "string"))


def test_precedence_and_associativity():
    assert shape(expr("1 + 2 * 3")) == ("+", 1, ("*", 2, 3))
    assert shape(expr("1 * 2 + 3")) == ("+", ("*", 1, 2), 3)
    assert shape(expr("2 ** 3 ** 2")) == ("**", 2, ("**", 3, 2))  # right-assoc
    assert shape(expr("-2 ** 2")) == ("-", ("**", 2, 2))
    assert shape(expr("2 ** -2")) == ("**", 2, ("-", 2))
    assert shape(expr("a - b - c")) == ("-", ("-", "a", "b"), "c")  # left-assoc
    assert shape(expr("a || b && c")) == ("||", "a", ("&&", "b", "c"))
    assert shape(expr("a == b && c")) == ("&&", ("==", "a", "b"), "c")
    assert shape(expr("1 .. n + 1")) == ("..", 1, ("+", "n", 1))
    assert shape(expr("a ?? b || c")) == ("??", "a", ("||", "b", "c"))
    assert shape(expr("a || b ?? c")) == ("??", ("||", "a", "b"), "c")
    assert shape(expr("a ?? b ?? c")) == ("??", "a", ("??", "b", "c"))
    assert shape(expr("a ? b : c ? d : e")) == ("?:", "a", "b", ("?:", "c", "d", "e"))
    assert shape(expr("(1 + 2) * 3")) == ("*", ("+", 1, 2), 3)


@pytest.mark.parametrize(
    ("source", "op"),
    [
        ("a + b", "+"),
        ("a - b", "-"),
        ("a * b", "*"),
        ("a / b", "/"),
        ("a // b", "//"),
        ("a % b", "%"),
        ("a ** b", "**"),
        ("a == b", "=="),
        ("a != b", "!="),
        ("a < b", "<"),
        ("a <= b", "<="),
        ("a > b", ">"),
        ("a >= b", ">="),
        ("a && b", "&&"),
        ("a and b", "&&"),  # normalized
        ("a || b", "||"),
        ("a or b", "||"),  # normalized
        ("a in b", "in"),
        ("a is b", "is"),
        ("a .. b", ".."),
        ("a ?? b", "??"),
    ],
)
def test_binary_operators(source, op):
    node = expr(source)
    assert isinstance(node, Binary) and node.op == op


def test_unary_and_negated_membership():
    assert expr("-x") == Unary("-", Name("x"))
    assert expr("!ready") == Unary("!", Name("ready"))
    assert expr("not ready") == Unary("!", Name("ready"))  # normalized
    assert expr("x is not null") == Unary("!", Binary("is", Name("x"), Literal(None, "null")))
    assert expr("x not in items") == Unary("!", Binary("in", Name("x"), Name("items")))


@pytest.mark.parametrize("op", ["=", "+=", "-=", "*=", "/=", "%="])
def test_assignment_operators(op):
    node = first(f"total {op} 1")
    assert isinstance(node, Assign) and node.op == op
    chained = first("a = b = 2")
    assert isinstance(chained.value, Assign)  # right-associative
    member = first("user.name = 'x'")
    assert member.target == Member(Name("user"), "name")
    indexed = first("items[0] = 'x'")
    assert indexed.target == Index(Name("items"), Literal(0, "int"))


def test_call_member_index_optional_chains():
    node = expr("response.data.items[0].name")
    assert node == Member(
        Index(Member(Member(Name("response"), "data"), "items"), Literal(0, "int")),
        "name",
    )
    optional = expr("user?.profile?.name")
    assert optional.optional is True
    assert optional.obj.optional is True
    call = expr("fetch(url, timeout=30, retries: 2)")
    assert isinstance(call, Call)
    assert call.args == [Name("url")]
    assert call.kwargs == [
        ("timeout", Literal(30, "int")),
        ("retries", Literal(2, "int")),
    ]
    assert expr("f()()").func == Call(Name("f"), [], [])


def test_new_this_super():
    assert expr("new User('ada')") == Call(Name("User"), [Literal("ada", "string")], [])
    assert expr("new shop.Order()").func == Member(Name("shop"), "Order")
    assert expr("this.name") == Member(Name("this"), "name")
    assert expr("super.greet()").func == Member(Name("super"), "greet")


def test_await_binds_to_postfix_only():
    node = expr("await fetch() + 1")
    assert node == Binary("+", Await(Call(Name("fetch"), [], [])), Literal(1, "int"))


def test_lambda_forms():
    fn_lambda = expr("fn(x: Int) => x * 2")
    assert isinstance(fn_lambda, Lambda)
    assert fn_lambda.params == [Param("x", TypeExpr("Int"))]
    assert shape(fn_lambda.body) == ("*", "x", 2)

    bare = expr("x => x + 1")
    assert bare.params == [Param("x")]
    paren = expr("(x, y = 1) => x + y")
    assert [p.name for p in paren.params] == ["x", "y"]
    assert paren.params[1].default == Literal(1, "int")

    async_fn = expr("async fn() => await fetch()")
    assert async_fn.is_async is True
    assert isinstance(async_fn.body, Await)
    assert expr("async x => x").is_async is True
    assert expr("async (x) => x").is_async is True

    block_body = expr("fn(x) => { return x * 2 }")
    assert isinstance(block_body.body, Block)
    # Lambda as a call argument.
    mapped = expr("items.map(x => x * 2)")
    assert isinstance(mapped.args[0], Lambda)


def test_match_expression_and_patterns():
    node = expr(
        """
        match value {
            0 => "zero",
            1 | 2 | -3 => "small",
            [first, second] if first > second => "desc",
            'text' => "word",
            true => "yes",
            null => "none",
            Color.Red => "red",
            other => other
        }
        """
    )
    assert isinstance(node, Match)
    assert node.subject == Name("value")
    patterns = [arm.pattern for arm in node.arms]
    assert patterns[0] == LiteralPattern(0, "int")
    assert isinstance(patterns[1], OrPattern)
    assert patterns[1].alternatives == [
        LiteralPattern(1, "int"),
        LiteralPattern(2, "int"),
        LiteralPattern(-3, "int"),
    ]
    assert isinstance(patterns[2], ListPattern)
    assert patterns[2].elements == [NamePattern("first"), NamePattern("second")]
    assert node.arms[2].guard == Binary(">", Name("first"), Name("second"))
    assert patterns[3] == LiteralPattern("text", "string")
    assert patterns[4] == LiteralPattern(True, "bool")
    assert patterns[5] == LiteralPattern(None, "null")
    assert patterns[6] == NamePattern("Color.Red")
    assert patterns[7] == NamePattern("other")

    wildcard = expr("match x { _ => 1 }")
    assert wildcard.arms[0].pattern == NamePattern("_")
    block_arm = expr("match x { 1 => { log('one')\n return 1 }, _ => 2 }")
    assert isinstance(block_arm.arms[0].body, Block)


def test_match_guard_bare_name_and_lambda_in_guard():
    # The guard is a bare name; the following => ends the arm, it is not
    # a lambda.  A lambda inside a call in the guard still parses.
    node = expr("match x { v if v => 1, w if check(w, y => y > 0) => 2, _ => 3 }")
    assert node.arms[0].guard == Name("v")
    assert isinstance(node.arms[1].guard.args[1], Lambda)


def test_interpolated_string_ast_and_spans():
    node = expr('"hi {user.name}!"')
    assert isinstance(node, InterpolatedString)
    assert node.parts[0] == "hi "
    assert node.parts[1] == Member(Name("user"), "name")
    assert node.parts[2] == "!"
    # Sub-expression spans point into the original source:
    # result = "hi {user.name}!"  ->  user starts at column 15.
    assert node.parts[1].span.col == 15
    assert expr('"plain"') == Literal("plain", "string")


# ---------------------------------------------------------------------------
# Parser: errors and recovery
# ---------------------------------------------------------------------------


def test_multiple_errors_collected_in_one_pass():
    source = """
    let = 3
    function broken( {
    class { }
    let ok = 1
    """
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse(source)
    diagnostics = excinfo.value.diagnostics
    assert len(diagnostics) >= 3
    assert all(d.code.startswith("SS2") for d in diagnostics)
    lines = [d.span.line for d in diagnostics]
    assert lines == sorted(lines)


def test_error_recovery_keeps_valid_declarations():
    tokens = tokenize("let = 3\nlet good = 1\nfunction fine() { return 2 }")
    parser = Parser(tokens, "test.spans")
    program = parser.parse_program()
    assert len(parser.diagnostics) == 1
    assert [type(node).__name__ for node in program.body] == [
        "VarDecl",
        "FunctionDecl",
    ]
    assert program.body[0].name == "good"


def test_errors_capped():
    source = "\n".join("let = 1" for _ in range(40))
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse(source)
    assert 0 < len(excinfo.value.diagnostics) <= 20


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ("x = ", "SS2004"),
        ("1 = x", "SS2003"),
        ("f() = x", "SS2003"),
        ("let function = 1", "SS2005"),
        ("class User {", "SS2001"),
        ("function f( { }", "SS2005"),
        ("match x { 1 2 }", "SS2001"),
        ("x = [1, 2", "SS2001"),
        ("x = {a: 1", "SS2001"),
        ("x = f(1", "SS2001"),
        ("interface I { name: String }", "SS2002"),
        ("break outer", "SS2002"),
    ],
)
def test_parser_error_codes(source, code):
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse(source)
    assert code in [d.code for d in excinfo.value.diagnostics]


def test_lexer_and_parser_errors_combined():
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse("let x = $\nlet = 2")
    codes = [d.code for d in excinfo.value.diagnostics]
    assert "SS1004" in codes and "SS2005" in codes


def test_deeply_nested_code_reports_instead_of_crashing():
    source = "x = " + "(" * 500 + "1" + ")" * 500
    with pytest.raises(SpanstackSyntaxError) as excinfo:
        parse(source)
    assert excinfo.value.diagnostics[0].code == "SS2011"


def test_empty_and_comment_only_sources():
    assert parse("") == Program(None, [], [])
    assert parse("// nothing\n# here\n/* at all */").body == []


def test_spans_on_nodes():
    program = parse("let x = 1\nprint(x)", "main.spans")
    decl, stmt = program.body
    assert (decl.span.line, decl.span.col) == (1, 1)
    assert decl.span.file == "main.spans"
    assert (stmt.span.line, stmt.span.col, stmt.span.end_col) == (2, 1, 9)
