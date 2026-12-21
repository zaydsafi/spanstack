# Every .spans example: checks clean, runs interpreted with expected
# output, and compiled-to-Python output matches the interpreter.
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from spanstack_http import TestClient
from spanstack_language import check_source, compile_source, run_file

HERE = Path(__file__).parent

EXPECTED = {
    "hello.spans": "Hello, Spanstack!\nBuild Anything. Connect Everything.\n",
    "fibonacci.spans": "[0, 1, 1, 2, 3, 5, 8, 13, 21, 34, 55]\n",
    "classes.spans": (
        "Hello, I am Salahuddin\nHELLO, I AM SALAHUDDIN!\nPoint(x=3, y=4)\ntrue\nColor.Blue\n10\n"
    ),
    "collections.spans": (
        "[2, 4, 6, 8, 10]\nSalahuddin\nno such key\nzero\npositive 7\npair 1,2\nsomething else\n"
    ),
    "async_interop.spans": '[4, 9, 16]\n12.0\n{"language": "spanstack", "milestone": 4}\n',
    "errors.spans": (
        "30\ncaught: age cannot be negative\nvalidation done\n"
        "python error caught: JSONDecodeError\n"
    ),
    "data.spans": "3\ntrue\n2\n2\ntrue\ntrue\n",
    "enterprise.spans": "true\nfalse\n6\ntrue\nnull\n",
    "plugins.spans": "true\nfalse\ntrue\ntrue\n",
    "ai.spans": (
        "[local deterministic provider — not a real model] Echo: hello from spanstack\n"
        "[local deterministic provider — not a real model] Echo: second hello\n"
        "256\ntrue\n"
    ),
}


@pytest.fixture(autouse=True)
def _local_ai_provider(monkeypatch):
    # ai.spans must stay offline/deterministic whatever the shell exports.
    monkeypatch.delenv("SPANSTACK_AI_PROVIDER", raising=False)
    monkeypatch.delenv("SPANSTACK_AI_MODEL", raising=False)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_example_checks_runs_and_compiles(name, capsys, tmp_path):
    path = HERE / name
    source = path.read_text(encoding="utf-8")
    assert check_source(source, filename=str(path)) == []

    run_file(path)
    assert capsys.readouterr().out == EXPECTED[name]

    compiled = tmp_path / f"compiled_{path.stem}.py"
    compiled.write_text(compile_source(source, filename=str(path)), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(compiled)], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == EXPECTED[name]


def test_web_controller_example():
    app_path = HERE / "web" / "app.spans"
    assert check_source(app_path.read_text(encoding="utf-8"), filename=str(app_path)) == []
    spec = importlib.util.spec_from_file_location("language_web_main", HERE / "web" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    client = TestClient(module.app)

    response = client.get("/users")
    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "data": [{"id": 1, "name": "Salahuddin"}, {"id": 2, "name": "Zaid"}],
    }
    assert client.get("/users/1").json() == {"id": 1, "name": "Salahuddin"}
    assert client.get("/users/99").status_code == 404
