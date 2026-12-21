# Milestone 10: JSONResponse native fast path byte parity.
from __future__ import annotations

import json
from typing import Any

from spanstack_http.response import JSONResponse, _dumps_json_body


def _stdlib(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def test_json_body_parity_with_stdlib() -> None:
    cases: list[Any] = [
        {"b": 1, "a": [1, 2.5, "xé", True, None]},  # key order preserved
        {"nested": {"deep": [{"k": "v"}]}},
        {"n": float("nan")},
        {"big": 2**70},  # beyond i64 -> fallback
        {1: "int key"},  # non-str key -> fallback
        [1, "a", 3.25],
        "plain",
        42,
        {"f": 0.1, "g": 1e20},
        {"empty_dict": {}, "empty_list": []},
    ]
    for case in cases:
        assert _dumps_json_body(case) == _stdlib(case)


def test_json_response_default_str_fallback() -> None:
    class Thing:
        def __str__(self) -> str:
            return "thing!"

    response = JSONResponse({"t": Thing()})
    assert response.body == b'{"t":"thing!"}'
    assert response.headers["content-type"] == "application/json"
