# spanstack-etl: pipelines, connectors, mapping, checks, cursors, history.
import csv
import json
import sqlite3
from datetime import date

import pytest
from spanstack_etl import (
    AddField,
    CsvSink,
    CsvSource,
    CustomCheck,
    InMemoryCursorStore,
    InMemoryRunHistory,
    IterableSource,
    JoinLite,
    JsonFileCursorStore,
    JsonRunHistory,
    JsonSink,
    JsonSource,
    ListSink,
    NdjsonSink,
    NdjsonSource,
    NotNull,
    Pipeline,
    PipelineError,
    RangeCheck,
    RegexCheck,
    RowCountCheck,
    RowError,
    SchemaMapping,
    SqliteSink,
    SqliteSource,
    Unique,
    coerce,
    dedupe,
    filter_rows,
    run_pipeline,
    sink_for,
    source_for,
)

PEOPLE = [
    {"id": "1", "Full Name": "Ada", "age": "36", "active": "yes", "joined": "2024-01-02"},
    {"id": "2", "Full Name": "Bob", "age": "41", "active": "no", "joined": "2024-03-04"},
    {"id": "3", "Full Name": "Cid", "age": "bad", "active": "true", "joined": "2024-05-06"},
]


def write_csv(path, rows, fieldnames):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def test_csv_to_ndjson_pipeline_with_mapping(tmp_path):
    src = tmp_path / "people.csv"
    write_csv(src, PEOPLE[:2], ["id", "Full Name", "age", "active", "joined"])
    dest = tmp_path / "out.ndjson"
    result = run_pipeline(
        "people",
        CsvSource(src),
        NdjsonSink(dest),
        mapping=SchemaMapping(
            rename={"Full Name": "name"},
            types={"id": "int", "age": "int", "active": "bool", "joined": "date"},
            defaults={"role": "member"},
        ),
    )
    assert result.ok and result.rows_read == 2 and result.rows_written == 2
    rows = [json.loads(line) for line in dest.read_text().splitlines()]
    assert rows[0] == {
        "id": 1,
        "name": "Ada",
        "age": 36,
        "active": True,
        "joined": "2024-01-02",
        "role": "member",
    }
    assert rows[1]["active"] is False


def test_mapping_drop_keep_only_and_defaults():
    mapping = SchemaMapping(
        rename={"a": "alpha"},
        drop=["secret"],
        keep_only=["alpha", "b", "c"],
        defaults={"c": lambda row: row["b"] * 2, "b": 10},
    )
    assert mapping.apply({"a": 1, "secret": "x", "other": 9}) == {
        "alpha": 1,
        "b": 10,
        "c": 20,
    }
    # Default fills None but not a present falsy value.
    assert SchemaMapping(defaults={"x": 5}).apply({"x": 0}) == {"x": 0}
    assert SchemaMapping(defaults={"x": 5}).apply({"x": None}) == {"x": 5}


def test_coerce_kinds():
    assert coerce("42", "int") == 42
    assert coerce(42.0, "int") == 42
    assert coerce("3.5", "float") == 3.5
    assert coerce("ON", "bool") is True
    assert coerce(0, "bool") is False
    assert coerce("2026-01-02", "date") == date(2026, 1, 2)
    assert coerce("", "int") is None
    assert coerce(None, "date") is None
    assert coerce(7, "str") == "7"
    assert coerce(" x ", lambda v: v.strip()) == "x"
    for bad, kind in [
        ("nope", "int"),
        ("maybe", "bool"),
        ("2026-13-01", "date"),
        (3.5, "int"),
        ("1", "wat"),
    ]:
        with pytest.raises(RowError):
            coerce(bad, kind)


def test_quarantine_bad_rows_and_continue():
    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource(PEOPLE),
        sink,
        mapping=SchemaMapping(rename={"Full Name": "name"}, types={"age": "int"}),
        on_error="quarantine",
    ).run()
    assert result.rows_written == 2 and result.rows_quarantined == 1
    assert result.quarantined[0].row_number == 3
    assert "age" in result.quarantined[0].errors[0]
    assert [r["name"] for r in sink.rows] == ["Ada", "Bob"]


def test_fail_mode_aborts_and_rolls_back_sqlite(tmp_path):
    db = tmp_path / "out.db"
    pipeline = Pipeline(
        "p",
        IterableSource(PEOPLE),
        SqliteSink(db, "people", mode="replace"),
        mapping=SchemaMapping(types={"age": "int"}),
    )
    with pytest.raises(PipelineError) as caught:
        pipeline.run()
    assert caught.value.result.status == "failed"
    assert caught.value.result.rows_written == 2  # written before the bad row
    conn = sqlite3.connect(db)
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='people'"
    ).fetchall()
    assert tables == []  # transaction rolled back


def test_skip_mode_counts_without_collecting():
    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource(PEOPLE),
        sink,
        mapping=SchemaMapping(types={"age": "int"}),
        on_error="skip",
    ).run()
    assert result.rows_quarantined == 1 and result.quarantined == []


def test_transforms_filter_map_addfield_callable():
    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource([{"n": i} for i in range(6)]),
        sink,
        transforms=[
            filter_rows(lambda r: r["n"] % 2 == 0),
            lambda r: {"n": r["n"] * 10},
            AddField("label", lambda r: f"n={r['n']}"),
        ],
    ).run()
    assert [r["n"] for r in sink.rows] == [0, 20, 40]
    assert sink.rows[1]["label"] == "n=20"
    assert result.rows_filtered == 3


def test_transform_row_failure_quarantined():
    def explode(row):
        if row["n"] == 2:
            raise ValueError("boom")
        return row

    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource([{"n": 1}, {"n": 2}, {"n": 3}]),
        sink,
        transforms=[explode],
        on_error="quarantine",
    ).run()
    assert [r["n"] for r in sink.rows] == [1, 3]
    assert result.quarantined[0].row_number == 2
    assert "boom" in result.quarantined[0].errors[0]


def test_dedupe_by_keys_and_whole_row():
    sink = ListSink()
    Pipeline(
        "p",
        IterableSource([{"id": 1, "v": "a"}, {"id": 1, "v": "b"}, {"id": 2, "v": "c"}]),
        sink,
        transforms=[dedupe(["id"])],
    ).run()
    assert sink.rows == [{"id": 1, "v": "a"}, {"id": 2, "v": "c"}]
    sink2 = ListSink()
    Pipeline(
        "p", IterableSource([{"a": 1}, {"a": 1}, {"a": 2}]), sink2, transforms=[dedupe()]
    ).run()
    assert sink2.rows == [{"a": 1}, {"a": 2}]


def test_join_lite_left_and_inner():
    right = [{"dept_id": 10, "dept": "Eng"}, {"dept_id": 20, "dept": "Ops"}]
    rows = [{"name": "Ada", "dept_id": 10}, {"name": "Bob", "dept_id": 99}]
    sink = ListSink()
    Pipeline(
        "p", IterableSource(rows), sink, transforms=[JoinLite(right, left_key="dept_id")]
    ).run()
    assert sink.rows == [
        {"name": "Ada", "dept_id": 10, "dept": "Eng"},
        {"name": "Bob", "dept_id": 99},
    ]
    sink2 = ListSink()
    Pipeline(
        "p",
        IterableSource(rows),
        sink2,
        transforms=[JoinLite(right, left_key="dept_id", how="inner", prefix="d_")],
    ).run()
    assert sink2.rows == [{"name": "Ada", "dept_id": 10, "d_dept_id": 10, "d_dept": "Eng"}]


def test_quality_checks_quarantine():
    rows = [
        {"id": 1, "email": "ada@example.com", "age": 36},
        {"id": 1, "email": "dup@example.com", "age": 20},  # unique
        {"id": 2, "email": None, "age": 20},  # not-null + regex pass
        {"id": 3, "email": "not-an-email", "age": 20},  # regex
        {"id": 4, "email": "old@example.com", "age": 200},  # range
        {"id": 5, "email": "kid@example.com", "age": -1},  # range
    ]
    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource(rows),
        sink,
        checks=[
            NotNull("email"),
            Unique("id"),
            RangeCheck("age", minimum=0, maximum=130),
            RegexCheck("email", r"[^@\s]+@[^@\s]+\.[^@\s]+"),
        ],
        on_error="quarantine",
    ).run()
    assert [r["id"] for r in sink.rows] == [1]
    assert result.rows_quarantined == 5
    messages = " | ".join(e for entry in result.quarantined for e in entry.errors)
    assert "duplicate" in messages and "must not be null" in messages
    assert "does not match" in messages and "above maximum" in messages


def test_quality_check_fail_mode_and_custom_check():
    sink = ListSink()
    with pytest.raises(PipelineError):
        Pipeline(
            "p",
            IterableSource([{"n": -1}]),
            sink,
            checks=[CustomCheck("positive", lambda r: r["n"] > 0 or "not positive")],
        ).run()
    assert sink.rows == []


def test_row_count_check_fails_run():
    sink = ListSink()
    with pytest.raises(PipelineError) as caught:
        Pipeline(
            "p",
            IterableSource([{"n": 1}]),
            sink,
            checks=[RowCountCheck(minimum=5)],
            on_error="quarantine",
        ).run()
    assert "below minimum" in str(caught.value)
    ok = Pipeline(
        "p",
        IterableSource([{"n": 1}, {"n": 2}]),
        ListSink(),
        checks=[RowCountCheck(minimum=1, maximum=5)],
    ).run()
    assert ok.rows_written == 2


def test_json_and_ndjson_sources(tmp_path):
    array = tmp_path / "a.json"
    array.write_text(json.dumps([{"n": 1}, {"n": 2}]))
    wrapped = tmp_path / "b.json"
    wrapped.write_text(json.dumps({"rows": [{"n": 3}]}))
    lines = tmp_path / "c.ndjson"
    lines.write_text('{"n": 4}\n\n{"n": 5}\n')
    assert list(JsonSource(array).read()) == [{"n": 1}, {"n": 2}]
    assert list(JsonSource(wrapped).read()) == [{"n": 3}]
    assert list(NdjsonSource(lines).read()) == [{"n": 4}, {"n": 5}]
    bad = tmp_path / "bad.ndjson"
    bad.write_text('{"n": 1}\nnot json\n')
    with pytest.raises(Exception, match="line 2"):
        list(NdjsonSource(bad).read())


def test_json_sink_and_csv_sink_columns(tmp_path):
    dest = tmp_path / "out.json"
    JsonSink(dest).write([{"n": 1, "when": date(2026, 1, 2)}])
    assert json.loads(dest.read_text()) == [{"n": 1, "when": "2026-01-02"}]

    csv_dest = tmp_path / "out.csv"
    CsvSink(csv_dest, fieldnames=["id", "name"]).write([{"id": 1, "name": "Ada"}, {"id": 2}])
    assert csv_dest.read_text().splitlines() == ["id,name", "1,Ada", "2,"]
    with pytest.raises(Exception, match="fieldnames"):
        CsvSink(tmp_path / "x.csv").write([{"a": 1}, {"a": 2, "b": 3}])


def test_sqlite_source_and_sink_roundtrip(tmp_path):
    db = tmp_path / "data.db"
    SqliteSink(db, "people", mode="replace").write(
        [{"id": 1, "name": "Ada", "score": 9.5}, {"id": 2, "name": "Bob", "score": 7.0}]
    )
    assert list(SqliteSource(db, table="people").read()) == [
        {"id": 1, "name": "Ada", "score": 9.5},
        {"id": 2, "name": "Bob", "score": 7.0},
    ]
    filtered = SqliteSource(db, query="SELECT name FROM people WHERE id > ?", params=(1,))
    assert list(filtered.read()) == [{"name": "Bob"}]
    # append + replace semantics
    SqliteSink(db, "people").write([{"id": 3, "name": "Cid", "score": 1.0}])
    assert len(list(SqliteSource(db, table="people").read())) == 3
    SqliteSink(db, "people", mode="replace").write([{"id": 9, "name": "Zed", "score": 0.0}])
    assert list(SqliteSource(db, table="people").read()) == [{"id": 9, "name": "Zed", "score": 0.0}]


def test_incremental_cursor_resume_in_memory():
    store = InMemoryCursorStore()
    rows = [{"id": i, "updated_at": f"2026-01-0{i}"} for i in range(1, 5)]
    sink = ListSink()
    first = Pipeline(
        "sync", IterableSource(rows), sink, cursor_column="updated_at", cursor_store=store
    ).run()
    assert first.rows_written == 4
    assert first.cursor_after == "2026-01-04"
    assert store.get("sync") == "2026-01-04"

    sink2 = ListSink()
    second = Pipeline(
        "sync",
        IterableSource(rows + [{"id": 5, "updated_at": "2026-01-05"}]),
        sink2,
        cursor_column="updated_at",
        cursor_store=store,
    ).run()
    assert sink2.rows == [{"id": 5, "updated_at": "2026-01-05"}]
    assert second.rows_skipped_cursor == 4
    assert second.cursor_before == "2026-01-04"


def test_incremental_cursor_numeric_and_file_store(tmp_path):
    store = JsonFileCursorStore(tmp_path / "cursors.json")
    sink = ListSink()
    Pipeline(
        "ids",
        IterableSource([{"id": 10}, {"id": 30}, {"id": 20}]),
        sink,
        cursor_column="id",
        cursor_store=store,
    ).run()
    assert store.get("ids") == 30  # max written, not last seen
    sink2 = ListSink()
    result = Pipeline(
        "ids",
        IterableSource([{"id": 25}, {"id": 31}]),
        sink2,
        cursor_column="id",
        cursor_store=JsonFileCursorStore(tmp_path / "cursors.json"),
    ).run()
    assert sink2.rows == [{"id": 31}] and result.rows_skipped_cursor == 1


def test_cursor_not_advanced_on_failed_run():
    store = InMemoryCursorStore({"sync": 1})
    with pytest.raises(PipelineError):
        Pipeline(
            "sync",
            IterableSource([{"id": 2, "age": "bad"}]),
            ListSink(),
            mapping=SchemaMapping(types={"age": "int"}),
            cursor_column="id",
            cursor_store=store,
        ).run()
    assert store.get("sync") == 1


def test_cursor_survives_mapping_rename():
    store = InMemoryCursorStore()
    sink = ListSink()
    Pipeline(
        "sync",
        IterableSource([{"ts": 5}, {"ts": 9}]),
        sink,
        mapping=SchemaMapping(rename={"ts": "updated_at"}),
        cursor_column="ts",
        cursor_store=store,
    ).run()
    assert store.get("sync") == 9
    assert sink.rows[0] == {"updated_at": 5}


def test_run_history_records_success_and_failure(tmp_path):
    history = InMemoryRunHistory()
    Pipeline("job", IterableSource([{"n": 1}]), ListSink(), history=history).run()
    with pytest.raises(PipelineError):
        Pipeline(
            "job",
            IterableSource([{"n": "x"}]),
            ListSink(),
            history=history,
            mapping=SchemaMapping(types={"n": "int"}),
        ).run()
    runs = history.runs("job")
    assert [r["status"] for r in runs] == ["success", "failed"]
    assert runs[0]["rows_written"] == 1 and runs[0]["duration_seconds"] >= 0
    assert runs[1]["errors"] and history.latest("job")["status"] == "failed"

    file_history = JsonRunHistory(tmp_path / "runs.jsonl")
    Pipeline("job", IterableSource([{"n": 1}]), ListSink(), history=file_history).run()
    assert JsonRunHistory(tmp_path / "runs.jsonl").runs()[0]["pipeline"] == "job"


def test_result_stats_and_to_dict():
    sink = ListSink()
    result = Pipeline(
        "p",
        IterableSource([{"n": i} for i in range(10)]),
        sink,
        transforms=[filter_rows(lambda r: r["n"] % 2 == 0)],
        checks=[RangeCheck("n", maximum=6)],
        on_error="quarantine",
    ).run()
    assert (result.rows_read, result.rows_written) == (10, 4)  # 0,2,4,6
    assert result.rows_quarantined == 1  # 8
    assert result.rows_filtered == 5
    payload = result.to_dict()
    assert payload["status"] == "success" and payload["pipeline"] == "p"
    assert result.duration_seconds is not None and result.duration_seconds >= 0


def test_source_sink_for_infers_format(tmp_path):
    src = tmp_path / "in.csv"
    write_csv(src, [{"n": "1"}], ["n"])
    dest = tmp_path / "out.ndjson"
    result = run_pipeline(
        "p", source_for(src), sink_for(dest), mapping=SchemaMapping(types={"n": "int"})
    )
    assert result.rows_written == 1
    assert json.loads(dest.read_text()) == {"n": 1}
    with pytest.raises(Exception, match="cannot infer"):
        source_for(tmp_path / "data.parquet")


def test_streaming_generator_source():
    def rows():
        for i in range(1000):
            yield {"n": i}

    sink = ListSink()
    result = Pipeline(
        "p", IterableSource(rows()), sink, transforms=[filter_rows(lambda r: r["n"] % 100 == 0)]
    ).run()
    assert result.rows_read == 1000 and result.rows_written == 10


def test_csv_source_rejects_duplicate_headers_and_extra_cells(tmp_path):
    dup = tmp_path / "dup.csv"
    dup.write_text("a,a\n1,2\n")
    with pytest.raises(Exception, match="duplicate headers"):
        list(CsvSource(dup).read())
    extra = tmp_path / "extra.csv"
    extra.write_text("a,b\n1,2,3\n")
    with pytest.raises(Exception, match="extra cells"):
        list(CsvSource(extra).read())


def test_unique_check_resets_between_runs():
    pipeline = Pipeline(
        "p", IterableSource([{"id": 1}]), ListSink(), checks=[Unique("id")], on_error="quarantine"
    )
    assert pipeline.run().rows_written == 1
    pipeline.source = IterableSource([{"id": 1}])
    assert pipeline.run().rows_written == 1  # not a duplicate of the prior run
