# Duck-typed response assertions.
#
# Works with spanstack_http.TestResponse (status_code / headers / json())
# and with lookalikes exposing status, a dict/json attribute, or raw
# body/content bytes — no import of spanstack_http required here.
from __future__ import annotations

import json
from typing import Any

__all__ = [
    "assert_header",
    "assert_json_contains",
    "assert_json_equals",
    "assert_status",
    "assert_text_contains",
]


def _status(response: Any) -> int:
    status = getattr(response, "status_code", None)
    if status is None:
        status = getattr(response, "status", None)
    if status is None:
        raise AssertionError(f"response {response!r} has no status_code/status")
    return int(status)


def _body_text(response: Any) -> str:
    text = getattr(response, "text", None)
    if isinstance(text, str):
        return text
    for attr in ("content", "body"):
        value = getattr(response, attr, None)
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8", errors="replace")
        if isinstance(value, str):
            return value
    return ""


def _json_body(response: Any) -> Any:
    json_attr = getattr(response, "json", None)
    if callable(json_attr):
        try:
            return json_attr()
        except Exception as exc:  # noqa: BLE001 - re-raised as assertion below
            raise AssertionError(
                f"response body is not valid JSON: {_body_text(response)[:200]!r}"
            ) from exc
    if json_attr is not None:
        return json_attr
    try:
        return json.loads(_body_text(response))
    except ValueError as exc:
        raise AssertionError(
            f"response body is not valid JSON: {_body_text(response)[:200]!r}"
        ) from exc


def assert_status(response: Any, expected: int) -> Any:
    actual = _status(response)
    if actual != expected:
        raise AssertionError(
            f"expected status {expected}, got {actual}; body: {_body_text(response)[:200]!r}"
        )
    return response


def _contains(actual: Any, expected: Any, path: str) -> None:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            raise AssertionError(f"at {path}: expected object, got {actual!r}")
        for key, value in expected.items():
            if key not in actual:
                raise AssertionError(f"at {path}: missing key {key!r} in {actual!r}")
            _contains(actual[key], value, f"{path}.{key}")
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) < len(expected):
            raise AssertionError(
                f"at {path}: expected list containing {expected!r}, got {actual!r}"
            )
        for index, value in enumerate(expected):
            _contains(actual[index], value, f"{path}[{index}]")
    elif actual != expected:
        raise AssertionError(f"at {path}: expected {expected!r}, got {actual!r}")


def assert_json_contains(response: Any, expected: Any) -> Any:
    """Assert the JSON body contains ``expected`` (recursive subset)."""
    _contains(_json_body(response), expected, "$")
    return response


def assert_json_equals(response: Any, expected: Any) -> Any:
    actual = _json_body(response)
    if actual != expected:
        raise AssertionError(f"expected JSON {expected!r}, got {actual!r}")
    return response


def assert_header(response: Any, name: str, expected: str | None = None) -> Any:
    headers = getattr(response, "headers", None)
    if headers is None:
        raise AssertionError(f"response {response!r} has no headers")
    value = None
    get = getattr(headers, "get", None)
    if callable(get):
        value = get(name)
        if value is None:
            value = get(name.lower())
    if value is None and isinstance(headers, dict):
        for key, item in headers.items():
            if str(key).lower() == name.lower():
                value = item
                break
    if value is None:
        raise AssertionError(f"missing response header {name!r}")
    if expected is not None and str(value) != expected:
        raise AssertionError(f"header {name!r}: expected {expected!r}, got {value!r}")
    return response


def assert_text_contains(response: Any, needle: str) -> Any:
    text = _body_text(response)
    if needle not in text:
        raise AssertionError(f"expected body to contain {needle!r}, got {text[:200]!r}")
    return response
