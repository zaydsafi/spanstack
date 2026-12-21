# Shared mock-transport helpers for spanstack-ai tests (offline; fake keys only).
# Kept in a uniquely named module (not conftest) so `mypy packages` does
# not collide with packages/spanstack-orm/tests/conftest.py.
from __future__ import annotations

import json as _json
from typing import Any

from spanstack_ai.types import TransportResponse

FAKE_KEY = "sk-" + "fake-test-key-do-not-use-" + "wxyz"  # clearly fake, tests only


class MockTransport:
    """Records calls; replies from a queue of TransportResponse / callables."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: Any,
        timeout: float | None,
    ) -> TransportResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "json": json_body,
                "timeout": timeout,
            }
        )
        if not self.responses:
            raise AssertionError(f"unexpected transport call {method} {url}")
        response = self.responses.pop(0)
        if callable(response):
            return response(method, url, headers, json_body, timeout)
        return response


def json_response(payload: Any, status: int = 200) -> TransportResponse:
    return TransportResponse(status=status, json=payload)


def sse_response(events: list[Any]) -> TransportResponse:
    lines = [f"data: {_json.dumps(e)}" for e in events] + ["data: [DONE]"]
    return TransportResponse(status=200, lines=lines)
