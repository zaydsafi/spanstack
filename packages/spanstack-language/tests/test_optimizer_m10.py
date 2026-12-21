# Milestone 10 optimizer: constant folding, dead-branch elimination,
# short-circuit preservation, toggle, and the member inline cache.
from __future__ import annotations

import pytest
from spanstack_language import compile_source, run_source
from spanstack_language.ast_nodes import Binary, If, Literal, walk
from spanstack_language.interpreter import SpanstackRuntimeError
from spanstack_language.loader import parse_source
from spanstack_language.optimizer import optimize_enabled, optimize_program


def values(source: str, **kwargs: object) -> dict[str, object]:
    return {k: v for k, v in run_source(source, **kwargs).items() if not callable(v)}  # type: ignore[arg-type]


def test_constant_folding_arithmetic_and_strings() -> None:
    src = """
    let a = 1 + 2 * 3
    let b = (10 - 4) / 2
    let c = "span" + "stack"
    let d = -5 + 3
    let e = 2 ** 10
    let f = 7 % 3
    let g = 1 < 2
    let h = !false
    let i = "x" * 3
    """
    assert values(src) == {
        "a": 7,
        "b": 3.0,
        "c": "spanstack",
        "d": -2,
        "e": 1024,
        "f": 1,
        "g": True,
        "h": True,
        "i": "xxx",
    }
    program = optimize_program(parse_source(src))
    assert not any(isinstance(n, Binary) for n in walk(program))


def test_division_by_zero_not_folded_into_compile_crash() -> None:
    # Folding must not raise at compile time; the runtime error (and its
    # catchability) is preserved exactly.
    program = optimize_program(parse_source("let q = 1 / 0"))
    assert any(isinstance(n, Binary) for n in walk(program))
    with pytest.raises(SpanstackRuntimeError):
        run_source("let q = 1 / 0")
    src = """
    let caught = "no"
    try { let q = 1 / 0 } catch { caught = "yes" }
    """
    assert values(src)["caught"] == "yes"
    assert values(src, optimize=False)["caught"] == "yes"


def test_type_error_not_folded() -> None:
    program = optimize_program(parse_source('let q = "a" - 1'))
    assert any(isinstance(n, Binary) for n in walk(program))
    with pytest.raises(SpanstackRuntimeError):
        run_source('let q = "a" - 1')


def test_unbounded_folding_refused() -> None:
    program = optimize_program(parse_source('let q = "x" * 1000000000'))
    assert any(isinstance(n, Binary) for n in walk(program))
    program = optimize_program(parse_source("let q = 2 ** 100000"))
    assert any(isinstance(n, Binary) for n in walk(program))


def test_short_circuit_preserved() -> None:
    src = """
    let a = false && missing_name
    let b = true || missing_name
    let c = true && (2 > 1)
    let d = false || (2 > 1)
    let e = null ?? 42
    let f = 0 ?? 42
    let g = "" ?? 42
    """
    expected = {"a": False, "b": True, "c": True, "d": True, "e": 42, "f": 0, "g": ""}
    assert values(src) == expected
    assert values(src, optimize=False) == expected


def test_short_circuit_side_effect_evaluated_once() -> None:
    src = """
    let calls = 0
    function bump() { calls = calls + 1; return true }
    let a = true && bump()
    let b = false || bump()
    let c = false && bump()
    let d = true || bump()
    """
    result = values(src)
    assert result["calls"] == 2
    assert (result["a"], result["b"], result["c"], result["d"]) == (True, True, False, True)


def test_dead_branch_elimination() -> None:
    src = """
    let x = 0
    if false { x = missing_name } else { x = 5 }
    if 1 > 2 { x = missing_name }
    while false { x = missing_name }
    let y = false ? missing_name : 9
    function f() { return 3; let unreachable = missing_name }
    let r = f()
    """
    result = values(src)
    assert result["x"] == 5
    assert result["y"] == 9
    assert result["r"] == 3
    program = optimize_program(parse_source(src))
    assert not any(isinstance(n, If) for n in walk(program))


def test_non_literal_condition_branch_kept() -> None:
    src = """
    let flag = true
    let x = 0
    if flag { x = 1 } else { x = 2 }
    """
    assert values(src)["x"] == 1
    program = optimize_program(parse_source(src))
    assert any(isinstance(n, If) for n in walk(program))


def test_interpolated_string_folding() -> None:
    src = 'let s = "sum={1 + 2}"'
    assert values(src)["s"] == "sum=3"
    program = optimize_program(parse_source(src))
    literals = [n for n in walk(program) if isinstance(n, Literal)]
    assert any(n.value == "sum=3" for n in literals)


def test_optimizer_toggle_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPANSTACK_NO_OPTIMIZE", "1")
    assert optimize_enabled() is False
    assert optimize_enabled(True) is True
    monkeypatch.delenv("SPANSTACK_NO_OPTIMIZE")
    assert optimize_enabled() is True
    assert optimize_enabled(False) is False


def test_compile_source_optimized_and_not() -> None:
    optimized = compile_source("let x = 1 + 2")
    assert "x = 3" in optimized
    plain = compile_source("let x = 1 + 2", optimize=False)
    assert "x = 3" not in plain


def test_member_inline_cache_correctness() -> None:
    src = """
    class Animal {
        name: String = "animal"
        function speak() -> String { return this.name }
    }
    class Dog extends Animal {
        name: String = "dog"
    }
    let d = new Dog()
    let total = 0
    let i = 0
    while i < 50 {
        total = total + len(d.speak())
        i = i + 1
    }
    d.name = "rex"
    let after = d.speak()
    let other = new Animal()
    let other_name = other.speak()
    """
    result = values(src)
    assert result["total"] == 150
    assert result["after"] == "rex"
    assert result["other_name"] == "animal"


def test_member_inline_cache_private_still_enforced() -> None:
    src = """
    class Vault {
        private code: Int = 42
        function reveal() -> Int { return this.code }
    }
    let v = new Vault()
    let ok = v.reveal()
    let ok2 = v.reveal()
    """
    result = run_source(src)
    assert result["ok"] == 42 and result["ok2"] == 42
    with pytest.raises(SpanstackRuntimeError, match="private"):
        run_source(src + "\nlet leaked = v.code\n")
