# Milestone 10: template caches are bounded LRU.
from __future__ import annotations

from pathlib import Path

from spanstack_templates import Environment


def test_dict_cache_bounded_and_lru() -> None:
    env = Environment({f"t{i}.html": f"<p>{i}</p>" for i in range(10)}, cache_size=3)
    for i in range(10):
        assert env.render(f"t{i}.html") == f"<p>{i}</p>"
    assert len(env._dict_cache) == 3
    # Most recent entries survive; rendering an evicted one still works.
    assert "t9.html" in env._dict_cache
    assert env.render("t0.html") == "<p>0</p>"
    assert len(env._dict_cache) == 3


def test_file_cache_bounded(tmp_path: Path) -> None:
    for i in range(6):
        (tmp_path / f"f{i}.html").write_text(f"<p>{i}</p>", encoding="utf-8")
    env = Environment(directory=tmp_path, cache_size=2)
    for i in range(6):
        assert env.render(f"f{i}.html") == f"<p>{i}</p>"
    assert len(env._file_cache) == 2
