# spanstack-importexport: streaming import/export, validation, reports.
import csv
import io
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest
from spanstack_importexport import (
    Importer,
    ImportFormatError,
    StreamingExporter,
    ValidationError,
    export_csv,
    export_data,
    export_error_rows,
    export_json,
    export_ndjson,
    import_csv,
    import_data,
    import_json,
    import_ndjson,
)

PEOPLE_CSV = "Full Name,E-mail,age\nAda Lovelace,ada@example.com,36\nBob,bad-email,41\n"


def test_import_csv_mapping_converters_and_validator():
    report = import_csv(
        PEOPLE_CSV,
        mapping={"Full Name": "name", "E-mail": "email"},
        converters={"age": int},
        validator=lambda row: "@" in row["email"] or "bad email",
    )
    assert report.total_rows == 2
    assert report.valid_rows == 1
    assert report.invalid_rows == 1
    assert report.imported_rows == 1
    assert not report.ok
    assert report.rows == [{"name": "Ada Lovelace", "email": "ada@example.com", "age": 36}]
    error = report.errors[0]
    assert error.row_number == 3  # header is line 1
    assert error.messages == ["bad email"]
    assert error.row["E-mail"] == "bad-email"


def test_import_csv_bom_and_quoting():
    text = '\ufeffname,note\n"Ada, A.","said ""hi""\nthen left"\n'
    report = import_csv(text)
    assert report.ok
    assert report.rows == [{"name": "Ada, A.", "note": 'said "hi"\nthen left'}]


def test_import_csv_from_path_and_binary_file(tmp_path):
    path = tmp_path / "people.csv"
    path.write_bytes(b"\xef\xbb\xbfname,age\nAda,36\n")
    assert import_csv(path).rows == [{"name": "Ada", "age": "36"}]
    assert import_csv(str(path)).total_rows == 1
    report = import_csv(io.BytesIO(b"name\nBob\n"))
    assert report.rows == [{"name": "Bob"}]


def test_import_csv_required_fields_and_converter_errors():
    report = import_csv(
        "name,age\n,36\nBob,not-a-number\n",
        required_fields=["name"],
        converters={"age": int},
    )
    assert report.valid_rows == 0
    assert report.errors[0].row_number == 2
    assert report.errors[0].messages == ["name is required"]
    assert "age:" in report.errors[1].message
    assert report.error_count == 2


def test_import_csv_extra_columns_strict_and_lenient():
    text = "name,age\nAda,36,extra\n"
    strict = import_csv(text)
    assert strict.invalid_rows == 1
    assert "extra columns" in strict.errors[0].message
    lenient = import_csv(text, strict_columns=False)
    assert lenient.rows == [{"name": "Ada", "age": "36"}]


def test_import_csv_delimiter_and_drop_unmapped():
    report = import_csv(
        "name;secret;age\nAda;x;36\n",
        delimiter=";",
        mapping={"name": "full_name"},
        drop_unmapped=True,
    )
    assert report.rows == [{"full_name": "Ada"}]


def test_import_csv_duplicate_headers_raise():
    with pytest.raises(ImportFormatError, match="duplicate"):
        import_csv("name,name\nAda,Bob\n")


def test_import_ndjson_streaming_errors_and_blank_lines():
    lines = iter(
        [
            '{"name": "Ada", "age": 36}\n',
            "\n",
            "not json\n",
            "[1, 2]\n",
            '{"name": "Bob"}\n',
        ]
    )
    report = import_ndjson(lines)
    assert report.total_rows == 4
    assert report.skipped_rows == 1
    assert report.valid_rows == 2
    assert [e.row_number for e in report.errors] == [3, 4]
    assert "invalid JSON" in report.errors[0].message
    assert report.errors[1].message == "row is not a JSON object"


def test_import_ndjson_bom_bytes():
    report = import_ndjson(b'\xef\xbb\xbf{"name": "Ada"}\n{"name": "Bob"}\n')
    assert [row["name"] for row in report.rows] == ["Ada", "Bob"]


def test_import_json_array_object_and_rows_wrapper():
    array = import_json('[{"name": "Ada"}, {"name": "Bob"}, 42]')
    assert array.valid_rows == 2
    assert array.errors[0].row_number == 3
    single = import_json('{"name": "Ada"}')
    assert single.rows == [{"name": "Ada"}]
    wrapped = import_json('{"rows": [{"name": "Ada"}]}')
    assert wrapped.rows == [{"name": "Ada"}]
    bom = import_json('\ufeff[{"name": "Ada"}]')
    assert bom.valid_rows == 1
    with pytest.raises(ImportFormatError, match="invalid JSON"):
        import_json("[{oops]")
    with pytest.raises(ImportFormatError, match="array of objects"):
        import_json("42")


def test_import_iterable_of_dicts():
    report = import_data(
        iter([{"name": "Ada"}, {"name": ""}]),
        "csv",
        required_fields=["name"],
    )
    assert report.valid_rows == 1
    assert report.errors[0].row_number == 2


def test_dry_run_validates_without_callbacks():
    seen, chunks = [], []
    report = import_csv(
        PEOPLE_CSV,
        mapping={"Full Name": "name", "E-mail": "email"},
        dry_run=True,
        on_row=seen.append,
        on_chunk=chunks.append,
        chunk_size=1,
    )
    assert report.dry_run
    assert report.valid_rows == 2
    assert report.imported_rows == 0
    assert seen == [] and chunks == []
    assert len(report.rows) == 2


def test_chunked_processing_and_collect_rows_off():
    chunks = []
    text = "n\n" + "\n".join(str(i) for i in range(10)) + "\n"
    report = import_csv(
        text,
        converters={"n": int},
        chunk_size=3,
        on_chunk=lambda rows: chunks.append([r["n"] for r in rows]),
        collect_rows=False,
    )
    assert chunks == [[0, 1, 2], [3, 4, 5], [6, 7, 8], [9]]
    assert report.rows == []
    assert report.imported_rows == 10


def test_large_csv_streams_from_generator():
    def lines():
        yield "n\n"
        for i in range(20000):
            yield f"{i}\n"

    total = []
    report = import_csv(
        lines(),
        converters={"n": int},
        collect_rows=False,
        chunk_size=1000,
        on_chunk=lambda rows: total.append(sum(r["n"] for r in rows)),
    )
    assert report.total_rows == 20000
    assert sum(total) == sum(range(20000))


def test_validator_return_forms_and_computed_fields():
    def validator(row):
        if row["name"] == "Ada":
            return {**row, "name": "Ada Lovelace"}
        if row["name"] == "Bob":
            raise ValidationError(["bob is banned", "really"])
        if row["name"] == "Cid":
            return ["cid problem"]
        return False

    report = import_ndjson(
        '{"name": "Ada"}\n{"name": "Bob"}\n{"name": "Cid"}\n{"name": "Dee"}\n',
        computed_fields={"upper": lambda row: row["name"].upper()},
        validator=validator,
    )
    assert report.rows == [{"name": "Ada Lovelace", "upper": "ADA"}]
    assert report.errors[0].messages == ["bob is banned", "really"]
    assert report.errors[1].messages == ["cid problem"]
    assert report.errors[2].messages == ["validation failed"]


def test_max_errors_truncates():
    report = import_csv(
        "name,age\n,1\n,2\n,3\n,4\n",
        required_fields=["name"],
        max_errors=2,
    )
    assert report.truncated
    assert report.invalid_rows == 2
    assert report.total_rows == 2


def test_report_summary_and_error_csv_export(tmp_path):
    report = import_csv(
        PEOPLE_CSV,
        mapping={"Full Name": "name", "E-mail": "email"},
        validator=lambda row: "@" in row["email"] or "bad email",
    )
    summary = report.summary()
    assert summary["total_rows"] == 2 and summary["ok"] is False
    assert report.to_dict()["errors"][0]["row_number"] == 3
    dest = tmp_path / "errors.csv"
    assert report.write_error_csv(dest) == 1
    rows = list(csv.DictReader(dest.open()))
    assert rows[0]["row_number"] == "3"
    assert rows[0]["errors"] == "bad email"
    assert rows[0]["Full Name"] == "Bob"
    buffer = io.StringIO()
    assert export_error_rows(report.errors, buffer) == 1
    assert "bad email" in buffer.getvalue()


def test_export_csv_mapping_columns_and_quoting():
    buffer = io.StringIO()
    rows = [
        {"name": "Ada, A.", "email": "ada@example.com", "secret": "x"},
        {"name": 'Bob "B"', "email": None, "secret": "y"},
    ]
    count = export_csv(rows, buffer, mapping={"name": "Full Name", "email": "E-mail"})
    assert count == 2
    assert buffer.getvalue() == ('Full Name,E-mail\n"Ada, A.",ada@example.com\n"Bob ""B""",\n')
    buffer2 = io.StringIO()
    export_csv(rows, buffer2, columns=[("email", "E-mail"), "name"])
    assert buffer2.getvalue().splitlines()[0] == "E-mail,name"


def test_export_csv_bom_and_empty_with_columns():
    buffer = io.BytesIO()
    export_csv([{"name": "Ada"}], buffer, bom=True)
    assert buffer.getvalue().startswith(b"\xef\xbb\xbfname\n")
    empty = io.StringIO()
    assert export_csv([], empty, columns=["name", "age"]) == 0
    assert empty.getvalue() == "name,age\n"


def test_export_json_streaming_generator_and_types():
    buffer = io.StringIO()
    rows = (
        {"name": name, "when": date(2026, 12, 21), "amount": Decimal("1.50")}
        for name in ["Ada", "Bob"]
    )
    assert export_json(rows, buffer) == 2
    parsed = json.loads(buffer.getvalue())
    assert parsed == [
        {"name": "Ada", "when": "2026-12-21", "amount": "1.50"},
        {"name": "Bob", "when": "2026-12-21", "amount": "1.50"},
    ]
    empty = io.StringIO()
    export_json([], empty)
    assert json.loads(empty.getvalue()) == []


def test_export_ndjson_and_round_trip():
    buffer = io.StringIO()
    rows = [{"name": "Ada", "tags": ["a", "b"]}, {"name": "Bob", "tags": []}]
    assert export_ndjson(rows, buffer) == 2
    report = import_ndjson(io.StringIO(buffer.getvalue()))
    assert report.ok and report.rows == rows


def test_streaming_exporter_incremental_and_path(tmp_path):
    path = tmp_path / "out.ndjson"
    with StreamingExporter(path, format="ndjson") as writer:
        writer.write_row({"n": 1})
        writer.write_rows([{"n": 2}, {"n": 3}])
        assert writer.count == 3
    assert path.read_text() == '{"n": 1}\n{"n": 2}\n{"n": 3}\n'
    with pytest.raises(Exception, match="closed"):
        writer.write_row({"n": 4})


def test_export_dataclass_and_nested_csv_value():
    @dataclass
    class Person:
        name: str
        age: int

    buffer = io.StringIO()
    export_data([Person("Ada", 36)], buffer, "json")
    assert json.loads(buffer.getvalue()) == [{"name": "Ada", "age": 36}]
    csv_buffer = io.StringIO()
    export_csv([{"name": "Ada", "tags": ["a", "b"]}], csv_buffer)
    assert '"[""a"", ""b""]"' in csv_buffer.getvalue()


def test_importer_reuse_and_bad_format():
    importer = Importer("jsonl", required_fields=["name"])
    assert importer.format == "ndjson"
    assert importer.run('{"name": "Ada"}\n').valid_rows == 1
    assert importer('{"name": ""}\n').invalid_rows == 1
    with pytest.raises(ImportFormatError, match="unsupported format"):
        Importer("xml")
    with pytest.raises(ImportFormatError, match="unsupported format"):
        export_data([], io.StringIO(), "yaml")


def test_round_trip_csv_export_then_import():
    rows = [{"name": "Ada, A.", "note": 'x "y"'}, {"name": "Bob", "note": ""}]
    buffer = io.StringIO()
    export_csv(rows, buffer, bom=True)
    report = import_csv(buffer.getvalue())
    assert report.ok
    assert report.rows == rows
