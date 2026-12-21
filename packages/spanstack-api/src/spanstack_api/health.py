# Health probes: /health/live and /health/ready with a checks registry.
#
# Liveness answers "is the process up" (only checks registered with
# kind="live" can fail it — keep those trivial).  Readiness answers
# "should traffic be sent here" and runs kind="ready" checks (the
# default): database pings, queue connections, etc.  A failing check
# yields 503 with per-check detail; checks may be sync or async and may
# return bool, (bool, detail) or {"status": ..., "detail": ...}.
from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any

from spanstack_api.middleware import ASGIApp, Receive, Scope, Send

__all__ = ["HealthMiddleware", "HealthRegistry", "mount_health"]

Check = Callable[[], Any]


class HealthRegistry:
    """Named health checks, split into live vs ready."""

    def __init__(self) -> None:
        self._checks: dict[str, tuple[str, Check]] = {}

    def register(self, name: str, check: Check, *, kind: str = "ready") -> Check:
        if kind not in ("live", "ready"):
            raise ValueError(f"health check kind must be 'live' or 'ready', got {kind!r}")
        if name in self._checks:
            raise ValueError(f"health check {name!r} is already registered")
        self._checks[name] = (kind, check)
        return check

    def check(self, name: str, *, kind: str = "ready") -> Callable[[Check], Check]:
        """Decorator form of :meth:`register`."""

        def decorator(fn: Check) -> Check:
            self.register(name, fn, kind=kind)
            return fn

        return decorator

    def names(self, kind: str | None = None) -> list[str]:
        return [
            name for name, (check_kind, _fn) in self._checks.items() if kind in (None, check_kind)
        ]

    async def run(self, kind: str) -> tuple[bool, dict[str, dict[str, Any]]]:
        results: dict[str, dict[str, Any]] = {}
        all_ok = True
        for name, (check_kind, fn) in self._checks.items():
            if check_kind != kind:
                continue
            try:
                outcome = fn()
                if inspect.isawaitable(outcome):
                    outcome = await outcome
                ok, detail = _interpret(outcome)
            except Exception as exc:  # noqa: BLE001 - a raising check is a failing check
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            results[name] = {"status": "ok" if ok else "error", "detail": detail}
            all_ok = all_ok and ok
        return all_ok, results


def _interpret(outcome: Any) -> tuple[bool, str | None]:
    if isinstance(outcome, bool):
        return outcome, None
    if isinstance(outcome, tuple) and len(outcome) == 2:
        return bool(outcome[0]), None if outcome[1] is None else str(outcome[1])
    if isinstance(outcome, dict):
        status = str(outcome.get("status", "ok")).lower()
        detail = outcome.get("detail")
        return status in ("ok", "pass", "up", "healthy"), None if detail is None else str(detail)
    if outcome is None:
        return True, None
    return bool(outcome), None


class HealthMiddleware:
    """Intercept the probe paths; delegate everything else to ``app``."""

    def __init__(
        self,
        app: ASGIApp,
        registry: HealthRegistry | None = None,
        *,
        live_path: str = "/health/live",
        ready_path: str = "/health/ready",
    ) -> None:
        self.app = app
        self.registry = registry or HealthRegistry()
        self.live_path = live_path
        self.ready_path = ready_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("method", "GET") not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "/")
        if path == self.live_path:
            kind = "live"
        elif path == self.ready_path:
            kind = "ready"
        else:
            await self.app(scope, receive, send)
            return
        ok, checks = await self.registry.run(kind)
        body = json.dumps({"status": "ok" if ok else "error", "checks": checks}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200 if ok else 503,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"" if scope.get("method") == "HEAD" else body,
            }
        )


def mount_health(
    app: ASGIApp,
    registry: HealthRegistry | None = None,
    *,
    live_path: str = "/health/live",
    ready_path: str = "/health/ready",
) -> HealthMiddleware:
    """Wrap ``app`` with /health/live + /health/ready probes.

    Returns the middleware; when no registry is passed, register checks
    on the returned object's ``.registry``.
    """
    return HealthMiddleware(app, registry, live_path=live_path, ready_path=ready_path)
