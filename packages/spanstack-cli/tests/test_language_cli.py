# CLI language commands: run / check / compile / repl (Milestone 4).
from __future__ import annotations

import builtins
import json

from spanstack_cli.main import main


def test_run_check_compile(tmp_path, capsys):
    source = tmp_path / "hello.spans"
    source.write_text('function main() {\n    print("hello {args[0]}")\n}\n', encoding="utf-8")
    assert main(["check", str(source)]) == 0
    assert "OK" in capsys.readouterr().out

    assert main(["run", str(source), "world"]) == 0
    assert capsys.readouterr().out == "hello world\n"

    output = tmp_path / "hello.py"
    assert main(["compile", str(source), "-o", str(output)]) == 0
    assert "def main" in output.read_text(encoding="utf-8")


def test_check_reports_diagnostics_and_json(tmp_path, capsys):
    bad = tmp_path / "bad.spans"
    bad.write_text('let x: Int = "nope"\nprint(undefined_name)\n', encoding="utf-8")
    assert main(["check", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "SS4001" in out and "SS3001" in out and "^" in out

    assert main(["check", "--json", str(bad)]) == 1
    diagnostics = json.loads(capsys.readouterr().out)
    assert [d["code"] for d in diagnostics] == ["SS4001", "SS3001"]
    assert diagnostics[0]["span"]["line"] == 1


def test_run_missing_file_and_runtime_error(tmp_path, capsys):
    assert main(["run", str(tmp_path / "nope.spans")]) == 1
    boom = tmp_path / "boom.spans"
    boom.write_text('throw "kaboom"\n', encoding="utf-8")
    assert main(["run", str(boom)]) == 1
    assert "kaboom" in capsys.readouterr().err


def test_repl_piped(monkeypatch, capsys):
    lines = iter(
        [
            "let x = 40",
            "x + 2",
            "function double(n: Int) -> Int {",
            "return n * 2",
            "}",
            "double(21)",
            "exit",
        ]
    )
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    assert main(["repl"]) == 0
    out = capsys.readouterr().out
    assert out.count("42") == 2
