# ETL (`spanstack-etl`)

Status: **TESTED (no parallelism/scheduling; JSON whole-document)** (0.18.0-alpha). Package README is the source; mirrored here.

Extract → transform → load pipelines for Spanstack. Stdlib-only,
streaming where the format allows it.

```python
from spanstack_etl import (
    CsvSource,
    JsonFileCursorStore,
    JsonRunHistory,
    NotNull,
    Pipeline,
    RangeCheck,
    SchemaMapping,
    SqliteSink,
    Unique,
    dedupe,
    filter_rows,
)

result = Pipeline(
    "people-sync",
    CsvSource("people.csv"),
    SqliteSink("warehouse.db", "people", mode="replace"),
    mapping=SchemaMapping(
        rename={"Full Name": "name"},
        types={"id": "int", "age": "int", "active": "bool", "joined": "date"},
        defaults={"role": "member"},
        drop=["internal_notes"],
    ),
    transforms=[filter_rows(lambda r: r["active"]), dedupe(["id"])],
    checks=[NotNull("name", "email"), Unique("id"), RangeCheck("age", minimum=0, maximum=130)],
    on_error="quarantine",  # or "fail" (default) / "skip"
    cursor_column="updated_at",  # incremental runs
    cursor_store=JsonFileCursorStore("cursors.json"),
    history=JsonRunHistory("runs.jsonl"),
).run()

result.rows_read, result.rows_written, result.rows_quarantined
result.quarantined  # [QuarantineEntry(row_number, row, errors)]
result.cursor_before, result.cursor_after
```

- **Connectors**: `CsvSource`/`CsvSink`, `JsonSource`/`JsonSink`,
  `NdjsonSource`/`NdjsonSink`, `SqliteSource(table=|query=, params=)` /
  `SqliteSink(db, table, mode="append"|"replace", columns=)`,
  `IterableSource`, `ListSink`. `source_for(path)` / `sink_for(path)`
  infer CSV/JSON/NDJSON from the suffix. CSV, NDJSON, SQLite and
  iterable sources stream row by row; JSON loads/writes whole
  documents (no streaming JSON parser in stdlib). SQLite loads are one
  transaction — a failed run rolls back. CSV sink columns come from
  `fieldnames=` or the first row (later extra keys are an error).
- **Schema mapping**: `rename`, `types` (`int`/`float`/`bool`/`date`/
  `datetime`/`str` or a callable; empty string/`None` → `None` for
  non-string kinds), `defaults` (value or `callable(row)`, filled when
  missing/`None`), `drop`, `keep_only`.
- **Transforms**: `filter_rows(fn)`, `map_rows(fn)` (return `None` to
  drop), plain callables, `AddField`, `dedupe(keys?)`, and
  `JoinLite(right, left_key=, how="left"|"inner", prefix=)` — a lookup
  join against a small in-memory right side (last duplicate wins, no
  many-to-many fan-out). Dedupe keeps one key tuple per distinct row.
- **Data quality**: `NotNull`, `Unique`, `RangeCheck`, `RegexCheck`
  (full match), `RowCountCheck` (end-of-run; breach always fails),
  `CustomCheck`. Bad rows follow `on_error`: `"fail"` aborts and
  raises `PipelineError` (partial `result` attached, sink aborted/
  rolled back), `"quarantine"` collects them with errors and source
  row numbers, `"skip"` counts only. Mapping/coercion and row-wise
  transform failures follow the same policy; stream-transform
  (dedupe/join/custom) exceptions are fatal.
- **Incremental cursors**: with `cursor_column`, rows at or below the
  stored watermark are skipped and, on success only, the watermark
  advances to the largest cursor value among written rows (numeric,
  date/datetime and string watermarks compare sensibly; ISO strings
  resume against datetime values). Stores: `InMemoryCursorStore`,
  `JsonFileCursorStore`. `run(cursor_value=...)` overrides the stored
  watermark for one run.
- **Run history**: every run (success or failure) records stats,
  duration, errors and cursor movement to `InMemoryRunHistory` or
  append-only `JsonRunHistory` (JSON lines).

Limits: no parallel/distributed execution and no scheduling (run it
from your own cron/queue); no schema inference beyond first-row CSV/
SQLite columns; a quarantined/filtered row below a later written
row's watermark is not revisited on resume; `Unique`/dedupe/join state
is in-memory, so very large distinct-key sets cost RAM; exactly-once
delivery across crashes is not guaranteed (SQLite sink rollback is
the one atomic target).
