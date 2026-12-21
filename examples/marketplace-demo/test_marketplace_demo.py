# Marketplace demo end-to-end (publish/search/install/enable/hook).
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("spanstack_plugins")
pytest.importorskip("spanstack_registry")


def _load_demo():
    path = Path(__file__).with_name("demo.py")
    spec = importlib.util.spec_from_file_location("marketplace_demo", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_flow(tmp_path, capsys):
    demo = _load_demo()
    proof = demo.run_demo(tmp_path / "work")
    assert proof["published"] == "hello-world@1.0.0"
    assert proof["search"] == ["hello-world"]
    assert proof["installed"] == {"hello-world": "1.0.0"}
    assert proof["greetings"] == ["Hello from hello-world"]
    output = capsys.readouterr().out
    assert "marketplace demo OK" in output
    assert (tmp_path / "work" / "project" / "spanstack-lock.json").is_file()
