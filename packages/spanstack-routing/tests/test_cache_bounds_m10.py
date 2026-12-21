# Milestone 10 bounded-cache audit: route match cache cap (1024).
from __future__ import annotations

from spanstack_http.request import Request
from spanstack_routing.router import _CACHE_LIMIT, Router


def _request(path: str) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": b"",
        "headers": [(b"host", b"example.test")],
    }
    return Request(scope)


def test_route_match_cache_bounded() -> None:
    router = Router()

    async def handler(request: Request) -> dict[str, str]:
        return {"ok": "yes"}

    router.add_route("/items/{id:int}", handler, methods=("GET",))
    for i in range(_CACHE_LIMIT + 50):
        matched = router._match(_request(f"/items/{i}"))
        assert matched is not None
    assert len(router._cache) <= _CACHE_LIMIT
