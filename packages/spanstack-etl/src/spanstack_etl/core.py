"""ETL pipelines: extract -> map/transform -> quality-check -> load.

A :class:`Pipeline` streams rows from a source through an optional
:class:`SchemaMapping`, a list of transforms and data-quality checks,
into a sink.  Bad rows either fail the run (``on_error="fail"``, the
default) or are quarantined/skipped with their errors recorded.
Incremental runs use a watermark cursor column whose value is stored
between runs; every run can be recorded in a run history.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .connectors import ETLError, Sink, Source


class PipelineError(ETLError):
    """A run failed; ``result`` carries the partial run record."""

    def __init__(self, message: str, result: RunResult | None = None) -> None:
        super().__init__(message)
        self.result = result


class RowError(ETLError):
    """One row failed mapping/coercion/transform/quality checks."""

    def __init__(self, messages: str | Iterable[str]) -> None:
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("; ".join(self.messages))


# ------------------------------------------------------------ schema mapping

_TRUE = {"true", "1", "yes", "y", "on", "t"}
_FALSE = {"false", "0", "no", "n", "off", "f"}


def coerce(value: Any, kind: str | Callable[[Any], Any]) -> Any:
    """Coerce ``value`` to ``kind`` ("int"/"float"/"bool"/"date"/"datetime"/"str"
    or a callable).  ``None`` and empty strings become ``None`` for
    non-string kinds.  Raises :class:`RowError` on failure."""
    if callable(kind):
        try:
            return kind(value)
        except RowError:
            raise
        except Exception as exc:
            raise RowError(f"coercion failed for {value!r}: {exc}") from exc
    kind = kind.lower()
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return "" if kind == "str" and value is not None else None
    try:
        if kind == "str":
            return value if isinstance(value, str) else str(value)
        if kind == "int":
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, float):
                if not value.is_integer():
                    raise ValueError(f"{value!r} is not a whole number")
                return int(value)
            return int(str(value).strip())
        if kind == "float":
            return float(str(value).strip()) if isinstance(value, str) else float(value)
        if kind == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                if value in (0, 1):
                    return bool(value)
                raise ValueError(f"{value!r} is not 0/1")
            text = str(value).strip().lower()
            if text in _TRUE:
                return True
            if text in _FALSE:
                return False
            raise ValueError(f"{value!r} is not a boolean")
        if kind == "date":
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            return date.fromisoformat(str(value).strip())
        if kind == "datetime":
            if isinstance(value, datetime):
                return value
            if isinstance(value, date):
                return datetime(value.year, value.month, value.day)
            return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise RowError(f"cannot coerce {value!r} to {kind}: {exc}") from exc
    raise RowError(f"unknown coercion type {kind!r}")


@dataclass
class SchemaMapping:
    """Rename / coerce / default / drop fields, applied in that order.

    - ``rename``: source field -> target field.
    - ``drop``: target fields to remove; ``keep_only``: keep just these.
    - ``defaults``: target field -> value or ``callable(row)``, filled
      when the field is missing or ``None``.
    - ``types``: target field -> coercion kind or callable (see
      :func:`coerce`); applied when the field is present.
    """

    rename: Mapping[str, str] = field(default_factory=dict)
    types: Mapping[str, str | Callable[[Any], Any]] = field(default_factory=dict)
    defaults: Mapping[str, Any] = field(default_factory=dict)
    drop: Iterable[str] = ()
    keep_only: Iterable[str] | None = None

    def apply(self, row: Mapping[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in row.items():
            out[self.rename.get(key, key)] = value
        drop = set(self.drop)
        if drop:
            out = {k: v for k, v in out.items() if k not in drop}
        if self.keep_only is not None:
            keep = set(self.keep_only)
            out = {k: v for k, v in out.items() if k in keep}
        # Constant defaults first, so callable defaults can read them.
        for name, default in self.defaults.items():
            if not callable(default) and out.get(name) is None:
                out[name] = default
        for name, default in self.defaults.items():
            if callable(default) and out.get(name) is None:
                out[name] = default(out)
        errors: list[str] = []
        for name, kind in self.types.items():
            if name in out:
                try:
                    out[name] = coerce(out[name], kind)
                except RowError as exc:
                    errors.extend(f"{name}: {m}" for m in exc.messages)
        if errors:
            raise RowError(errors)
        return out


# ---------------------------------------------------------------- transforms


@runtime_checkable
class Transform(Protocol):
    """Row-stream transform: rows in, rows out (may filter/expand)."""

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]: ...


class Filter:
    """Keep rows where ``predicate(row)`` is truthy."""

    def __init__(self, predicate: Callable[[dict[str, Any]], bool]) -> None:
        self.predicate = predicate

    def transform_row(self, row: dict[str, Any]) -> dict[str, Any] | None:
        return row if self.predicate(row) else None

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        return (row for row in rows if self.predicate(row))


class Map:
    """Replace each row with ``fn(row)``; returning ``None`` drops it."""

    def __init__(self, fn: Callable[[dict[str, Any]], dict[str, Any] | None]) -> None:
        self.fn = fn

    def transform_row(self, row: dict[str, Any]) -> dict[str, Any] | None:
        mapped = self.fn(row)
        return dict(mapped) if mapped is not None else None

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        for row in rows:
            mapped = self.transform_row(row)
            if mapped is not None:
                yield mapped


class AddField:
    """Add/overwrite one field: a constant or ``callable(row)``."""

    def __init__(self, name: str, value: Any) -> None:
        self.name = name
        self.value = value

    def transform_row(self, row: dict[str, Any]) -> dict[str, Any]:
        row = dict(row)
        row[self.name] = self.value(row) if callable(self.value) else self.value
        return row

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        for row in rows:
            yield self.transform_row(row)


class Dedupe:
    """Drop later rows whose key fields repeat an earlier row.

    Streams, but keeps one key tuple per distinct row in memory.
    ``keys=None`` dedupes on the whole row.
    """

    def __init__(self, keys: Iterable[str] | None = None) -> None:
        self.keys = list(keys) if keys is not None else None

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        seen: set[tuple[Any, ...]] = set()
        for row in rows:
            if self.keys is None:
                marker = tuple(sorted((k, _hashable(v)) for k, v in row.items()))
            else:
                marker = tuple(_hashable(row.get(k)) for k in self.keys)
            if marker in seen:
                continue
            seen.add(marker)
            yield row


def _hashable(value: Any) -> Any:
    try:
        hash(value)
    except TypeError:
        return json.dumps(value, sort_keys=True, default=str)
    return value


class JoinLite:
    """Left/inner join against a small right side held in memory.

    ``right`` is an iterable of row dicts or a source with ``read()``.
    Matched right fields are merged in (optionally ``prefix``-ed; the
    right join key is dropped when it shares the left key's name).
    Duplicate right keys: the last row wins.  This is a lookup join,
    not a general relational join — no many-to-many fan-out.
    """

    def __init__(
        self,
        right: Iterable[Mapping[str, Any]] | Source,
        *,
        left_key: str,
        right_key: str | None = None,
        how: str = "left",
        prefix: str = "",
    ) -> None:
        if how not in ("left", "inner"):
            raise ETLError(f"JoinLite how must be 'left' or 'inner', got {how!r}")
        self.right = right
        self.left_key = left_key
        self.right_key = right_key or left_key
        self.how = how
        self.prefix = prefix

    def apply(self, rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        right_rows = (
            self.right.read() if hasattr(self.right, "read") else iter(self.right)  # type: ignore[union-attr]
        )
        lookup: dict[Any, dict[str, Any]] = {}
        for row in right_rows:
            lookup[_hashable(row.get(self.right_key))] = dict(row)
        for row in rows:
            match = lookup.get(_hashable(row.get(self.left_key)))
            if match is None:
                if self.how == "left":
                    yield row
                continue
            merged = dict(row)
            for key, value in match.items():
                if key == self.right_key and not self.prefix:
                    continue
                merged[f"{self.prefix}{key}"] = value
            yield merged


def filter_rows(predicate: Callable[[dict[str, Any]], bool]) -> Filter:
    return Filter(predicate)


def map_rows(fn: Callable[[dict[str, Any]], dict[str, Any] | None]) -> Map:
    return Map(fn)


def dedupe(keys: Iterable[str] | None = None) -> Dedupe:
    return Dedupe(keys)


def join_lite(right: Any, **kwargs: Any) -> JoinLite:
    return JoinLite(right, **kwargs)


# ------------------------------------------------------------- quality checks


@runtime_checkable
class QualityCheck(Protocol):
    """Per-row check returning error messages ([] means the row passes)."""

    name: str

    def check(self, row: Mapping[str, Any]) -> list[str]: ...


class NotNull:
    """Fields must be present and not None/empty-string."""

    def __init__(self, *fields: str) -> None:
        self.fields = fields
        self.name = f"not_null({', '.join(fields)})"

    def check(self, row: Mapping[str, Any]) -> list[str]:
        return [
            f"{name} must not be null"
            for name in self.fields
            if row.get(name) is None or row.get(name) == ""
        ]


class Unique:
    """Key fields must not repeat across the run (stateful, in-memory)."""

    def __init__(self, *fields: str) -> None:
        if not fields:
            raise ETLError("Unique needs at least one field")
        self.fields = fields
        self.name = f"unique({', '.join(fields)})"
        self._seen: set[tuple[Any, ...]] = set()

    def reset(self) -> None:
        self._seen.clear()

    def check(self, row: Mapping[str, Any]) -> list[str]:
        marker = tuple(_hashable(row.get(name)) for name in self.fields)
        if marker in self._seen:
            return [f"duplicate {self.name}: {marker!r}"]
        self._seen.add(marker)
        return []


class RangeCheck:
    """Numeric field must lie within [minimum, maximum] (either optional).

    ``None`` passes (pair with :class:`NotNull` to forbid it);
    non-numeric values fail.
    """

    def __init__(
        self, field: str, *, minimum: float | None = None, maximum: float | None = None
    ) -> None:
        if minimum is None and maximum is None:
            raise ETLError("RangeCheck needs minimum and/or maximum")
        self.field = field
        self.minimum = minimum
        self.maximum = maximum
        self.name = f"range({field})"

    def check(self, row: Mapping[str, Any]) -> list[str]:
        value = row.get(self.field)
        if value is None:
            return []
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [f"{self.field}={value!r} is not numeric"]
        if self.minimum is not None and value < self.minimum:
            return [f"{self.field}={value} below minimum {self.minimum}"]
        if self.maximum is not None and value > self.maximum:
            return [f"{self.field}={value} above maximum {self.maximum}"]
        return []


class RegexCheck:
    """String field must fully match ``pattern``; ``None`` passes."""

    def __init__(self, field: str, pattern: str) -> None:
        self.field = field
        self.pattern = re.compile(pattern)
        self.name = f"regex({field})"

    def check(self, row: Mapping[str, Any]) -> list[str]:
        value = row.get(self.field)
        if value is None:
            return []
        if not isinstance(value, str) or not self.pattern.fullmatch(value):
            return [f"{self.field}={value!r} does not match {self.pattern.pattern!r}"]
        return []


class RowCountCheck:
    """The run must write between ``minimum`` and ``maximum`` rows.

    Evaluated once at the end of the run; a breach fails the run even
    in quarantine mode (there is no single bad row to quarantine).
    """

    def __init__(self, *, minimum: int | None = None, maximum: int | None = None) -> None:
        if minimum is None and maximum is None:
            raise ETLError("RowCountCheck needs minimum and/or maximum")
        self.minimum = minimum
        self.maximum = maximum
        self.name = "row_count"

    def check(self, row: Mapping[str, Any]) -> list[str]:
        return []

    def check_count(self, written: int) -> list[str]:
        errors = []
        if self.minimum is not None and written < self.minimum:
            errors.append(f"wrote {written} rows, below minimum {self.minimum}")
        if self.maximum is not None and written > self.maximum:
            errors.append(f"wrote {written} rows, above maximum {self.maximum}")
        return errors


class CustomCheck:
    """Wrap ``fn(row) -> None/True | False | message | [messages]``."""

    def __init__(self, name: str, fn: Callable[[Mapping[str, Any]], Any]) -> None:
        self.name = name
        self.fn = fn

    def check(self, row: Mapping[str, Any]) -> list[str]:
        outcome = self.fn(row)
        if outcome is None or outcome is True:
            return []
        if outcome is False:
            return [f"{self.name} failed"]
        if isinstance(outcome, str):
            return [outcome]
        return [str(item) for item in outcome]


# ------------------------------------------------------------------- cursors


@runtime_checkable
class CursorStore(Protocol):
    """Watermark persistence, keyed by pipeline/cursor name."""

    def get(self, key: str) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...


class InMemoryCursorStore:
    def __init__(self, initial: Mapping[str, Any] | None = None) -> None:
        self.values: dict[str, Any] = dict(initial or {})

    def get(self, key: str) -> Any:
        return self.values.get(key)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = _cursor_jsonable(value)


class JsonFileCursorStore:
    """Cursors in one JSON file ``{key: watermark}`` (rewritten on set)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ETLError(f"cursor file {self.path} is corrupt: {exc}") from exc
        if not isinstance(data, dict):
            raise ETLError(f"cursor file {self.path} must contain a JSON object")
        return data

    def get(self, key: str) -> Any:
        return self._load().get(key)

    def set(self, key: str, value: Any) -> None:
        data = self._load()
        data[key] = _cursor_jsonable(value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)


def _cursor_jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _cursor_key(value: Any) -> tuple[int, Any]:
    """Comparable form of a watermark: numbers < dates < strings.

    ISO date/datetime strings compare as datetimes, so a stored
    watermark string resumes correctly against datetime row values.
    """
    if isinstance(value, bool):
        return (0, float(value))
    if isinstance(value, (int, float)):
        return (0, float(value))
    if isinstance(value, datetime):
        return (1, value.replace(tzinfo=None))
    if isinstance(value, date):
        return (1, datetime(value.year, value.month, value.day))
    text = str(value)
    try:
        return (1, datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None))
    except ValueError:
        pass
    try:
        return (0, float(text))
    except ValueError:
        return (2, text)


# --------------------------------------------------------------- run history


@dataclass
class QuarantineEntry:
    """A rejected row with its errors and 1-based source position."""

    row_number: int
    row: dict[str, Any]
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"row_number": self.row_number, "row": self.row, "errors": self.errors}


@dataclass
class RunResult:
    """Stats for one pipeline run (also the run-history record)."""

    pipeline: str
    run_id: str
    status: str  # "success" | "failed"
    started_at: datetime
    finished_at: datetime | None = None
    rows_read: int = 0
    rows_written: int = 0
    rows_quarantined: int = 0
    rows_filtered: int = 0
    rows_skipped_cursor: int = 0
    errors: list[str] = field(default_factory=list)
    quarantined: list[QuarantineEntry] = field(default_factory=list)
    cursor_before: Any = None
    cursor_after: Any = None

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def ok(self) -> bool:
        return self.status == "success"

    def to_dict(self, *, include_quarantined: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "pipeline": self.pipeline,
            "run_id": self.run_id,
            "status": self.status,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_seconds": self.duration_seconds,
            "rows_read": self.rows_read,
            "rows_written": self.rows_written,
            "rows_quarantined": self.rows_quarantined,
            "rows_filtered": self.rows_filtered,
            "rows_skipped_cursor": self.rows_skipped_cursor,
            "errors": list(self.errors),
            "cursor_before": _cursor_jsonable(self.cursor_before),
            "cursor_after": _cursor_jsonable(self.cursor_after),
        }
        if include_quarantined:
            out["quarantined"] = [entry.to_dict() for entry in self.quarantined]
        return out


@runtime_checkable
class RunHistory(Protocol):
    def record(self, result: RunResult) -> None: ...

    def runs(self, pipeline: str | None = None) -> list[dict[str, Any]]: ...


class InMemoryRunHistory:
    def __init__(self) -> None:
        self._runs: list[dict[str, Any]] = []

    def record(self, result: RunResult) -> None:
        self._runs.append(result.to_dict())

    def runs(self, pipeline: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self._runs if pipeline is None or r["pipeline"] == pipeline]

    def latest(self, pipeline: str | None = None) -> dict[str, Any] | None:
        rows = self.runs(pipeline)
        return rows[-1] if rows else None


class JsonRunHistory:
    """Append-only JSON-lines run history file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def record(self, result: RunResult) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(result.to_dict(), default=str) + "\n")

    def runs(self, pipeline: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return [r for r in rows if pipeline is None or r.get("pipeline") == pipeline]

    def latest(self, pipeline: str | None = None) -> dict[str, Any] | None:
        rows = self.runs(pipeline)
        return rows[-1] if rows else None


# ------------------------------------------------------------------ pipeline


class Pipeline:
    """One extract -> transform -> load job.

    ``transforms`` items are :class:`Transform` objects or plain
    callables ``row -> row | None``.  ``on_error`` decides what a bad
    row (mapping/coercion/transform/quality failure) does:

    - ``"fail"`` (default): abort the run, roll back/abort the sink,
      raise :class:`PipelineError` with the partial result attached.
    - ``"quarantine"``: skip the row, collect it in
      ``result.quarantined`` with its errors, keep going.
    - ``"skip"``: skip and count only.

    ``cursor_column`` enables incremental runs: rows whose cursor value
    is <= the stored watermark are skipped, and on success the
    watermark advances to the largest cursor value among *written*
    rows.  It is stored under ``cursor_key`` (default: pipeline name)
    in ``cursor_store``.  Note the honest limit: if a quarantined or
    filtered row sits below a later written row's watermark, a resume
    will not revisit it.
    """

    def __init__(
        self,
        name: str,
        source: Source,
        sink: Sink,
        *,
        mapping: SchemaMapping | None = None,
        transforms: Iterable[Transform | Callable[[dict[str, Any]], Any]] = (),
        checks: Iterable[QualityCheck] = (),
        on_error: str = "fail",
        cursor_column: str | None = None,
        cursor_store: CursorStore | None = None,
        cursor_key: str | None = None,
        history: RunHistory | None = None,
        max_quarantined: int | None = None,
    ) -> None:
        if on_error not in ("fail", "quarantine", "skip"):
            raise ETLError(f"on_error must be fail/quarantine/skip, got {on_error!r}")
        if cursor_column is not None and cursor_store is None:
            cursor_store = InMemoryCursorStore()
        self.name = name
        self.source = source
        self.sink = sink
        self.mapping = mapping
        self.transforms = [
            item if hasattr(item, "apply") else Map(item)  # type: ignore[arg-type]
            for item in transforms
        ]
        self.checks = list(checks)
        self.on_error = on_error
        self.cursor_column = cursor_column
        self.cursor_store = cursor_store
        self.cursor_key = cursor_key or name
        self.history = history
        self.max_quarantined = max_quarantined

    def run(self, *, cursor_value: Any = None) -> RunResult:
        """Execute the pipeline. ``cursor_value`` overrides the stored
        watermark for this run (the new watermark is still stored)."""
        result = RunResult(
            pipeline=self.name,
            run_id=uuid.uuid4().hex[:12],
            status="success",
            started_at=datetime.now(UTC),
        )
        for check in self.checks:
            reset = getattr(check, "reset", None)
            if callable(reset):
                reset()
        if self.cursor_column is not None:
            assert self.cursor_store is not None
            result.cursor_before = (
                cursor_value if cursor_value is not None else self.cursor_store.get(self.cursor_key)
            )
        try:
            self._execute(result)
        except PipelineError:
            result.status = "failed"
            result.finished_at = datetime.now(UTC)
            if self.history is not None:
                self.history.record(result)
            raise
        except Exception as exc:  # source/sink/connector failures
            result.status = "failed"
            result.errors.append(f"{type(exc).__name__}: {exc}")
            result.finished_at = datetime.now(UTC)
            if self.history is not None:
                self.history.record(result)
            raise PipelineError(str(exc), result) from exc
        result.finished_at = datetime.now(UTC)
        if self.history is not None:
            self.history.record(result)
        return result

    def _execute(self, result: RunResult) -> None:
        stream: Iterator[tuple[int, dict[str, Any], Any]] = self._extract(result)
        for transform in self.transforms:
            stream = self._apply_transform(transform, stream, result)
        self.sink.open()
        try:
            for row_number, row, cursor_value in stream:
                errors = self._check_row(row)
                if errors:
                    self._reject(result, row_number, row, errors)
                    continue
                self.sink.write_row(row)
                result.rows_written += 1
                self._advance_cursor(result, cursor_value)
            count_errors: list[str] = []
            for check in self.checks:
                check_count = getattr(check, "check_count", None)
                if callable(check_count):
                    count_errors.extend(check_count(result.rows_written))
            if count_errors:
                raise PipelineError("; ".join(count_errors), result)
        except BaseException:
            self.sink.abort()
            raise
        self.sink.close()
        result.rows_filtered = (
            result.rows_read
            - result.rows_written
            - result.rows_quarantined
            - result.rows_skipped_cursor
        )
        if self.cursor_column is not None and result.cursor_after is not None:
            assert self.cursor_store is not None
            self.cursor_store.set(self.cursor_key, result.cursor_after)
        elif self.cursor_column is not None:
            result.cursor_after = result.cursor_before

    def _extract(self, result: RunResult) -> Iterator[tuple[int, dict[str, Any], Any]]:
        watermark = (
            _cursor_key(result.cursor_before)
            if self.cursor_column is not None and result.cursor_before is not None
            else None
        )
        for number, raw in enumerate(self.source.read(), start=1):
            result.rows_read += 1
            row = dict(raw)
            if self.cursor_column is not None and watermark is not None:
                value = row.get(self.cursor_column)
                if value is None or _cursor_key(value) <= watermark:
                    result.rows_skipped_cursor += 1
                    continue
            cursor_value = row.get(self.cursor_column) if self.cursor_column else None
            if self.mapping is not None:
                try:
                    row = self.mapping.apply(row)
                except RowError as exc:
                    self._reject(result, number, row, exc.messages)
                    continue
            yield number, row, cursor_value

    def _apply_transform(
        self,
        transform: Transform,
        stream: Iterator[tuple[int, dict[str, Any], Any]],
        result: RunResult,
    ) -> Iterator[tuple[int, dict[str, Any], Any]]:
        transform_row = getattr(transform, "transform_row", None)
        if callable(transform_row):
            # Row-wise transform: a failure rejects just that row
            # (fail/quarantine/skip per on_error) and the stream lives.
            for number, row, cursor_value in stream:
                try:
                    mapped = transform_row(row)
                except RowError as exc:
                    self._reject(result, number, row, exc.messages)
                    continue
                except Exception as exc:
                    self._reject(
                        result,
                        number,
                        row,
                        [f"transform failed: {type(exc).__name__}: {exc}"],
                    )
                    continue
                if mapped is not None:
                    yield number, mapped, cursor_value
            return
        # Stream transform (dedupe/join/custom): row numbers ride along
        # via a queue of inputs consumed so far.  Built-ins emit rows
        # derived from inputs in order, so the oldest pending number is
        # a sound source position (approximate for expanding customs).
        # An exception here is fatal: the generator cannot resume.
        pending: list[tuple[int, Any]] = []

        def numbered() -> Iterator[dict[str, Any]]:
            for number, row, cursor_value in stream:
                pending.append((number, cursor_value))
                yield row

        try:
            for row in transform.apply(numbered()):
                number, cursor_value = pending.pop(0) if pending else (0, None)
                yield number, row, cursor_value
        except PipelineError:
            raise
        except Exception as exc:
            raise PipelineError(
                f"stream transform failed: {type(exc).__name__}: {exc}", result
            ) from exc

    def _check_row(self, row: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        for check in self.checks:
            try:
                errors.extend(check.check(row))
            except Exception as exc:
                errors.append(f"{check.name}: {type(exc).__name__}: {exc}")
        return errors

    def _reject(
        self, result: RunResult, row_number: int, row: dict[str, Any], errors: list[str]
    ) -> None:
        if self.on_error == "fail":
            result.errors.extend(errors)
            raise PipelineError(f"row {row_number}: " + "; ".join(errors), result)
        result.rows_quarantined += 1
        if self.on_error == "quarantine" and (
            self.max_quarantined is None or len(result.quarantined) < self.max_quarantined
        ):
            result.quarantined.append(
                QuarantineEntry(row_number=row_number, row=dict(row), errors=list(errors))
            )

    def _advance_cursor(self, result: RunResult, value: Any) -> None:
        # ``value`` is the row's pre-mapping cursor value, carried
        # alongside the row so renames/transforms cannot lose it.
        if self.cursor_column is None or value is None:
            return
        if result.cursor_after is None or _cursor_key(value) > _cursor_key(result.cursor_after):
            result.cursor_after = value


def run_pipeline(name: str, source: Source, sink: Sink, **kwargs: Any) -> RunResult:
    """Convenience: build a :class:`Pipeline` and run it once."""
    return Pipeline(name, source, sink, **kwargs).run()
