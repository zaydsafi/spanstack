"""Spanstack standard library modules (``spanstack.*`` imports).

``get_stdlib_module(name)`` returns a namespace object or ``None``:

* ``spanstack.math``   -- sqrt/floor/ceil/abs/min/max/pi/e/pow (+ sin/cos/log)
* ``spanstack.string`` -- upper/lower/trim/split/join/contains/replace/
  starts_with/ends_with/length
* ``spanstack.json``   -- parse/stringify (Spanstack values <-> JSON text)
* ``spanstack.http``   -- ``Response`` with ``.json/.text/.html/.notFound``
  static helpers and a ``Request`` placeholder.  Helpers return real
  ``spanstack_http`` response objects when that package is importable, else
  plain dicts ``{"status": ..., "body": ..., "headers": {...}}``.
  The framework bridge is a lazy import: this package has zero runtime deps.
* ``spanstack.time``   -- ``now()`` (epoch seconds) and async ``sleep(seconds)``
* ``spanstack.random`` -- seeded RNG: ``seed(n)``, ``random()``, ``randint(a,b)``,
  ``choice(list)``.  Default seed is fixed (42) so programs are reproducible
  until ``seed`` is called.
* ``spanstack.ai``     -- ``chat(prompt)`` / ``embed(text)`` / ``providers()``
  (Milestone 6).  Lazy bridge to the ``spanstack-ai`` package: this package
  keeps zero hard dependencies, and importing ``spanstack.ai`` only fails
  when a function is called without ``spanstack-ai`` installed.  Provider
  and model come from the environment (``SPANSTACK_AI_PROVIDER`` default
  ``local`` — a deterministic offline stand-in, NOT a real model;
  ``SPANSTACK_AI_MODEL``; API keys from per-provider env vars only).
* ``spanstack.data``   -- ``load_csv(source)`` / ``load_json(source)`` /
  ``load_workbook(path)`` / ``table(records)`` / ``describe(t)`` /
  ``query(t, dsl)`` / ``group_by(t, keys, aggs)`` / ``pivot(...)`` /
  ``chart(t, type, x, y, title)`` (SVG text) / ``report(title, t)``
  (HTML text) (Milestone 9).  Lazy bridge to the ``spanstack-data``
  package, same zero-hard-dependency rule as ``spanstack.ai``.  Analytics
  helpers return plain record lists (list of dicts) so Spanstack code can
  print/iterate them directly; ``load_*``/``table`` return core
  ``Table``/``Workbook`` objects.
* ``spanstack.enterprise`` -- ``current_tenant()`` / ``totp(secret)`` /
  ``verify_totp(secret, code)`` / ``permission_matches(g, r)`` /
  ``audit_verify(path)`` (Milestone 11).  Lazy bridge to the
  ``spanstack-enterprise`` package, same zero-hard-dependency rule.
* ``spanstack.plugins`` -- ``hooks()`` / ``permissions()`` /
  ``satisfies(version, range)`` / ``list_plugins(project)``
  (Milestone 12).  Lazy bridge to ``spanstack-plugins``.
"""

from __future__ import annotations

import asyncio
import json as _json
import math as _math
import random as _random
import time as _time
from types import SimpleNamespace
from typing import Any


def _math_module() -> SimpleNamespace:
    return SimpleNamespace(
        sqrt=_math.sqrt,
        floor=lambda x: _math.floor(x),
        ceil=lambda x: _math.ceil(x),
        abs=abs,
        min=lambda *a: min(a[0]) if len(a) == 1 else min(a),
        max=lambda *a: max(a[0]) if len(a) == 1 else max(a),
        pow=lambda a, b: a**b,
        sin=_math.sin,
        cos=_math.cos,
        log=_math.log,
        pi=_math.pi,
        e=_math.e,
    )


def _string_module() -> SimpleNamespace:
    return SimpleNamespace(
        upper=lambda s: str(s).upper(),
        lower=lambda s: str(s).lower(),
        trim=lambda s: str(s).strip(),
        split=lambda s, sep=None: str(s).split(sep),
        join=lambda sep, parts: str(sep).join(str(p) for p in parts),
        contains=lambda s, sub: sub in s,
        replace=lambda s, old, new: str(s).replace(old, new),
        starts_with=lambda s, prefix: str(s).startswith(prefix),
        ends_with=lambda s, suffix: str(s).endswith(suffix),
        length=lambda s: len(s),
    )


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple, range)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    fields = getattr(value, "_fields", None)
    if isinstance(fields, dict):  # Spanstack instance -> field dict
        return {k: _jsonable(v) for k, v in fields.items()}
    if hasattr(value, "value") and hasattr(value, "name"):  # enum variant
        return _jsonable(value.value)
    return str(value)


def _json_module() -> SimpleNamespace:
    return SimpleNamespace(
        parse=lambda text: _json.loads(text),
        stringify=lambda value: _json.dumps(_jsonable(value), ensure_ascii=False),
    )


def _http_response(body: Any, status: int, content_type: str) -> Any:
    try:
        from spanstack_http import Response as _HttpResponse
    except Exception:
        return {
            "status": status,
            "body": body if isinstance(body, str) else _json.dumps(_jsonable(body)),
            "headers": {"content-type": content_type},
        }
    if content_type.startswith("application/json"):
        from spanstack_http import JSONResponse

        return JSONResponse(_jsonable(body), status_code=status)
    return _HttpResponse(
        body if isinstance(body, str) else str(body),
        status_code=status,
        media_type=content_type,
    )


class Response:
    """``spanstack.http`` Response: helpers build framework responses.

    ``Response(body, status)`` itself returns a ``spanstack_http.Response``
    when available, else a dict-like ``{"status", "body", "headers"}``.
    """

    def __new__(cls, body: Any = "", status: int = 200) -> Any:
        return _http_response(body, status, "text/plain; charset=utf-8")

    @staticmethod
    def json(data: Any, status: int = 200) -> Any:
        return _http_response(data, status, "application/json")

    @staticmethod
    def text(body: Any, status: int = 200) -> Any:
        return _http_response(str(body), status, "text/plain; charset=utf-8")

    @staticmethod
    def html(body: Any, status: int = 200) -> Any:
        return _http_response(str(body), status, "text/html; charset=utf-8")

    @staticmethod
    def notFound(message: Any = "Not Found") -> Any:
        return _http_response(str(message), 404, "text/plain; charset=utf-8")

    # snake_case alias
    not_found = notFound


class Request:
    """Placeholder request type for controller signatures (Milestone 4)."""

    def __init__(self, method: str = "GET", path: str = "/", **kwargs: Any) -> None:
        self.method = method
        self.path = path
        self.headers: dict[str, str] = kwargs.get("headers", {})
        self.query: dict[str, str] = kwargs.get("query", {})
        self.body: Any = kwargs.get("body")


def _http_module() -> SimpleNamespace:
    return SimpleNamespace(Response=Response, Request=Request)


def _time_module() -> SimpleNamespace:
    async def sleep(seconds: float) -> None:
        await asyncio.sleep(float(seconds))

    return SimpleNamespace(now=lambda: _time.time(), sleep=sleep)


def _random_module() -> SimpleNamespace:
    rng = _random.Random(42)
    return SimpleNamespace(
        seed=lambda n: rng.seed(n),
        random=lambda: rng.random(),
        randint=lambda a, b: rng.randint(int(a), int(b)),
        choice=lambda items: rng.choice(list(items)),
    )


def _ai_client() -> Any:
    try:
        from spanstack_ai import AIClient
    except ImportError as exc:
        raise RuntimeError(
            "spanstack.ai requires the spanstack-ai package, "
            "which is not installed in this environment"
        ) from exc
    # Env-configured (SPANSTACK_AI_PROVIDER default "local", keys from env
    # vars only). A fresh client per call keeps env changes effective.
    return AIClient.from_env()


def _ai_module() -> SimpleNamespace:
    def chat(prompt: Any, system: Any = None, model: Any = None) -> str:
        from spanstack_ai import Message

        messages = []
        if system:
            messages.append(Message.system(str(system)))
        messages.append(Message.user(str(prompt)))
        response = _ai_client().chat(messages, model=str(model) if model else None)
        return str(response.text)

    def embed(text: Any, model: Any = None) -> list[float]:
        result = _ai_client().embed(str(text), model=str(model) if model else None)
        return list(result.vectors[0]) if result.vectors else []

    def providers() -> list[str]:
        try:
            from spanstack_ai import list_providers
        except ImportError as exc:
            raise RuntimeError(
                "spanstack.ai requires the spanstack-ai package, which is not "
                "installed in this environment"
            ) from exc
        return list(list_providers())

    return SimpleNamespace(chat=chat, embed=embed, providers=providers)


def _data_core() -> Any:
    try:
        import spanstack_data
    except ImportError as exc:
        raise RuntimeError(
            "spanstack.data requires the spanstack-data package, which is not "
            "installed in this environment"
        ) from exc
    return spanstack_data


def _data_table(core: Any, value: Any) -> Any:
    """Records / dict / Table -> core Table."""
    if isinstance(value, core.Table):
        return value
    data = _jsonable(value)
    if isinstance(data, dict) and "columns" in data and "rows" in data:
        return core.Table(data["columns"], data["rows"])
    records = data if isinstance(data, list) else [data]
    from_records = getattr(core.Table, "from_records", None)
    if callable(from_records):
        return from_records(records)
    columns: list[str] = []
    for record in records:
        if isinstance(record, dict):
            for key in record:
                if str(key) not in columns:
                    columns.append(str(key))
    return core.Table(columns, [dict(r) if isinstance(r, dict) else {} for r in records])


def _data_records(table: Any) -> list[dict[str, Any]]:
    if isinstance(table, dict):
        if "columns" in table and "rows" in table:
            columns = [str(getattr(c, "name", c)) for c in table["columns"]]
            return [
                _jsonable(row)
                if isinstance(row, dict)
                else dict(zip(columns, _jsonable(row), strict=False))
                for row in table["rows"]
            ]
        return [_jsonable(table)]
    to_records = getattr(table, "to_records", None)
    if callable(to_records):
        return [_jsonable(row) for row in to_records()]
    columns = [str(getattr(c, "name", c)) for c in (getattr(table, "columns", []) or [])]
    records = []
    for row in getattr(table, "rows", []) or []:
        if isinstance(row, dict):
            records.append(_jsonable(row))
        else:
            records.append(dict(zip(columns, _jsonable(list(row)), strict=False)))
    return records


def _data_module() -> SimpleNamespace:
    import io as _io
    import os as _os

    def load_csv(source: Any) -> Any:
        core = _data_core()
        text = str(source)
        if "\n" not in text and _os.path.isfile(text):
            with open(text, encoding="utf-8-sig") as stream:
                text = stream.read()
        last: Exception | None = None
        for args in ((_io.StringIO(text),), (text,)):
            try:
                loaded = core.read_csv(*args)
                break
            except TypeError as exc:
                last = exc
        else:
            raise RuntimeError(f"spanstack.data load_csv failed: {last}")
        return loaded if isinstance(loaded, core.Table) else _data_table(core, loaded)

    def load_json(source: Any) -> Any:
        core = _data_core()
        text = str(source)
        if "\n" not in text and _os.path.isfile(text):
            with open(text, encoding="utf-8-sig") as stream:
                text = stream.read()
        read_json = getattr(core, "read_json", None)
        if callable(read_json):
            for args in ((_io.StringIO(text),), (text,)):
                try:
                    loaded = read_json(*args)
                    return loaded if isinstance(loaded, core.Table) else _data_table(core, loaded)
                except TypeError:
                    continue
        return _data_table(core, _json.loads(text))

    def load_workbook(path: Any) -> Any:
        core = _data_core()
        try:
            return core.load_workbook(str(path))
        except TypeError:
            return core.load_workbook(path)

    def table(records: Any) -> Any:
        return _data_table(_data_core(), records)

    def describe(value: Any) -> list[dict[str, Any]]:
        core = _data_core()
        return _data_records(_data_table(core, value).describe())

    def query(value: Any, dsl: Any) -> list[dict[str, Any]]:
        core = _data_core()
        return _data_records(_data_table(core, value).query(str(dsl)))

    def group_by(value: Any, keys: Any, aggs: Any = None) -> list[dict[str, Any]]:
        core = _data_core()
        key_list = [keys] if isinstance(keys, str) else list(_jsonable(keys))
        return _data_records(_data_table(core, value).group_by(key_list, _jsonable(aggs) or {}))

    def pivot(
        value: Any, index: Any, columns: Any, values: Any, agg: Any = "sum"
    ) -> list[dict[str, Any]]:
        core = _data_core()
        result = _data_table(core, value).pivot(
            index=str(index),
            columns=str(columns),
            values=str(values),
            aggfunc=str(agg),
        )
        return _data_records(result)

    def chart(
        value: Any,
        chart_type: Any = "bar",
        x: Any = None,
        y: Any = None,
        title: Any = "",
    ) -> str:
        core = _data_core()
        kwargs: dict[str, Any] = {
            "type": str(chart_type),
            "title": str(title or ""),
            "data": _data_table(core, value),
            "x": str(x) if x is not None else None,
            "y": str(y) if y is not None else None,
        }
        while kwargs:
            try:
                spec = core.ChartSpec(**kwargs)
                break
            except TypeError as exc:
                import re as _re

                match = _re.search(r"unexpected keyword argument '(\w+)'", str(exc))
                if match and match.group(1) in kwargs and match.group(1) != "data":
                    kwargs.pop(match.group(1))
                    continue
                raise
        svg = core.render_chart(spec)
        return svg.decode("utf-8", errors="replace") if isinstance(svg, bytes) else str(svg)

    def report(title: Any, value: Any = None, text: Any = None) -> str:
        core = _data_core()
        builder = core.Report(str(title))
        if text:
            builder.add_text(str(text))
        if value is not None:
            builder.add_table(_data_table(core, value))
        html = builder.render_html()
        return html.decode("utf-8", errors="replace") if isinstance(html, bytes) else str(html)

    def workbook(name: Any = "Workbook") -> Any:
        core = _data_core()
        for kwargs in ({"name": str(name)}, {"title": str(name)}, {}):
            try:
                return core.Workbook(**kwargs)
            except TypeError:
                continue
        return core.Workbook(str(name))

    return SimpleNamespace(
        load_csv=load_csv,
        load_json=load_json,
        load_workbook=load_workbook,
        table=table,
        from_records=table,
        describe=describe,
        query=query,
        group_by=group_by,
        pivot=pivot,
        chart=chart,
        chart_svg=chart,
        report=report,
        report_html=report,
        workbook=workbook,
    )


_queue_singleton: Any = None


def _queue_instance() -> Any:
    global _queue_singleton
    if _queue_singleton is None:
        try:
            from spanstack_queues import MemoryBackend, Queue, SQLiteBackend
        except ImportError as exc:
            raise RuntimeError(
                "spanstack.queue requires the spanstack-queues package, which is not "
                "installed in this environment"
            ) from exc
        import os

        db = os.environ.get("SPANSTACK_QUEUE_DB")
        _queue_singleton = Queue(SQLiteBackend(db) if db else MemoryBackend())
    return _queue_singleton


def _queue_module() -> SimpleNamespace:
    def dispatch(name: Any, payload: Any = None, queue: Any = None, delay: Any = None) -> str:
        job = _queue_instance().dispatch(
            str(name),
            _jsonable(payload) if isinstance(payload, dict) else {},
            queue=str(queue) if queue else None,
            delay=float(delay) if delay is not None else None,
        )
        return str(job.id)

    def stats() -> dict[str, Any]:
        return dict(_queue_instance().stats())

    def failed() -> list[dict[str, Any]]:
        return [job.to_dict() for job in _queue_instance().failed()]

    return SimpleNamespace(dispatch=dispatch, stats=stats, failed=failed)


def _enterprise_module() -> SimpleNamespace:
    def _ent() -> Any:
        try:
            import spanstack_enterprise
        except ImportError as exc:
            raise RuntimeError(
                "spanstack.enterprise requires the spanstack-enterprise package, "
                "which is not installed in this environment"
            ) from exc
        return spanstack_enterprise

    def current_tenant() -> Any:
        tenant = _ent().current_tenant()
        return tenant.to_dict() if tenant is not None else None

    def totp(secret: Any) -> str:
        return str(_ent().totp_code(str(secret)))

    def verify_totp(secret: Any, code: Any) -> bool:
        return bool(_ent().verify_totp(str(secret), str(code)))

    def permission_matches(granted: Any, required: Any) -> bool:
        return bool(_ent().permission_matches(str(granted), str(required)))

    def audit_verify(path: Any) -> bool:
        log = _ent().AuditLog(str(path))
        try:
            ok, _bad = log.verify()
            return bool(ok)
        finally:
            log.close()

    return SimpleNamespace(
        current_tenant=current_tenant,
        totp=totp,
        verify_totp=verify_totp,
        permission_matches=permission_matches,
        audit_verify=audit_verify,
    )


def _plugins_module() -> SimpleNamespace:
    def _plugins() -> Any:
        try:
            import spanstack_plugins
        except ImportError as exc:
            raise RuntimeError(
                "spanstack.plugins requires the spanstack-plugins package, "
                "which is not installed in this environment"
            ) from exc
        return spanstack_plugins

    def hooks() -> list[str]:
        return sorted(str(h) for h in _plugins().HOOKS)

    def permissions() -> list[str]:
        return sorted(str(p) for p in _plugins().PERMISSIONS)

    def satisfies(version: Any, version_range: Any) -> bool:
        return bool(_plugins().satisfies(str(version), str(version_range)))

    def list_plugins(project: Any) -> list[dict[str, Any]]:
        return [dict(item) for item in _plugins().plugin_list(str(project))]

    return SimpleNamespace(
        hooks=hooks, permissions=permissions, satisfies=satisfies, list_plugins=list_plugins
    )


_BUILDERS = {
    "spanstack.math": _math_module,
    "spanstack.string": _string_module,
    "spanstack.json": _json_module,
    "spanstack.http": _http_module,
    "spanstack.time": _time_module,
    "spanstack.random": _random_module,
    "spanstack.ai": _ai_module,
    "spanstack.data": _data_module,
    "spanstack.queue": _queue_module,
    "spanstack.enterprise": _enterprise_module,
    "spanstack.plugins": _plugins_module,
}

_cache: dict[str, SimpleNamespace] = {}


def get_stdlib_module(name: str) -> SimpleNamespace | None:
    """Return the stdlib namespace for ``name`` (e.g. ``spanstack.math``)."""
    builder = _BUILDERS.get(name)
    if builder is None:
        return None
    if name not in _cache:
        _cache[name] = builder()
    return _cache[name]


__all__ = ["Request", "Response", "get_stdlib_module"]
