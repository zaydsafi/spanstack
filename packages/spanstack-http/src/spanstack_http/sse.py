# Server-Sent Events (Milestone 5).
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, Iterable
from typing import Any

from spanstack_http.response import StreamingResponse

SSE_HEADERS = {
    "cache-control": "no-cache",
    "x-accel-buffering": "no",
    "connection": "keep-alive",
}


def format_sse(
    data: Any,
    *,
    event: str | None = None,
    id: str | int | None = None,  # noqa: A002 - SSE field name
    retry: int | None = None,
) -> str:
    """Format one SSE event block (terminated by a blank line).

    Dict/list data is JSON-encoded; multi-line strings become one
    ``data:`` line per line, per the SSE specification.
    """
    if isinstance(data, (dict, list)):
        text = json.dumps(data, ensure_ascii=False, default=str)
    else:
        text = str(data)
    lines: list[str] = []
    if event:
        lines.append(f"event: {event}")
    if id is not None:
        lines.append(f"id: {id}")
    if retry is not None:
        lines.append(f"retry: {int(retry)}")
    for line in text.splitlines() or [""]:
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"


def _coerce_event(item: Any) -> str:
    if isinstance(item, str) and item.startswith(("data:", "event:", "id:", "retry:", ":")):
        return item if item.endswith("\n\n") else item.rstrip("\n") + "\n\n"
    if isinstance(item, dict) and "data" in item:
        return format_sse(
            item["data"],
            event=item.get("event"),
            id=item.get("id"),
            retry=item.get("retry"),
        )
    return format_sse(item)


class SSEResponse(StreamingResponse):
    """Stream Server-Sent Events from an (async) iterable.

    Items may be plain values (sent as ``data:``), dicts with
    ``data``/``event``/``id``/``retry`` keys, or pre-formatted SSE
    strings. ``heartbeat`` (seconds) emits ``: heartbeat`` comment
    lines while an async source is idle so proxies keep the
    connection open; it only applies to async iterables.
    """

    def __init__(
        self,
        events: AsyncIterable[Any] | Iterable[Any],
        *,
        heartbeat: float | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        merged = {**SSE_HEADERS, **(headers or {})}
        super().__init__(
            self._stream(events, heartbeat),
            status_code=status_code,
            headers=merged,
            media_type="text/event-stream; charset=utf-8",
        )

    @staticmethod
    async def _stream(
        events: AsyncIterable[Any] | Iterable[Any], heartbeat: float | None
    ) -> AsyncIterable[str]:
        if hasattr(events, "__aiter__"):
            iterator = events.__aiter__()  # type: ignore[union-attr]
            pending: asyncio.Task[Any] | None = None
            while True:
                if pending is None:
                    pending = asyncio.ensure_future(iterator.__anext__())
                try:
                    if heartbeat:
                        item = await asyncio.wait_for(asyncio.shield(pending), heartbeat)
                    else:
                        item = await pending
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                except StopAsyncIteration:
                    break
                pending = None
                yield _coerce_event(item)
        else:
            for item in events:  # type: ignore[union-attr]
                yield _coerce_event(item)
