# Bulk import/export (`spanstack-importexport`, 0.16.0-alpha)

Streaming CSV / JSON / NDJSON import and export for Spanstack. Stdlib-only.

```python
from spanstack_importexport import export_csv, import_csv

report = import_csv(
    "people.csv",  # path, file-like, bytes,
    mapping={"Full Name": "name", "E-mail": "email"},  # lines, dicts, or text
    required_fields=["name", "email"],
    converters={"age": int},
    validator=lambda row: "@" in row["email"] or "bad email",
    chunk_size=500,
    on_chunk=insert_rows,  # lists of valid rows
    collect_rows=False,  # large input: don't retain
)
report.total_rows, report.valid_rows, report.invalid_rows, report.ok
for error in report.errors:  # RowError
    print(error.row_number, error.messages, error.row)
report.write_error_csv("errors.csv")  # row_number, errors, raw cols

dry = import_csv("people.csv", dry_run=True)  # validate only, no callbacks
count = export_csv(rows, "out.csv", mapping={"name": "Full Name"}, bom=True)
```

- Import: `import_csv` / `import_json` / `import_ndjson` /
  `import_data(source, format, ...)` or a reusable `Importer(format, ...)`.
  CSV and NDJSON stream row by row (no full load); JSON loads the whole
  document (array of objects, a single object, or `{"rows": [...]}`).
  A UTF-8 BOM is tolerated in every format; CSV quoting/delimiter/
  quotechar are configurable.
- Row pipeline: column `mapping` (rename; `drop_unmapped=True` to keep
  only mapped), `converters` (field → callable), `computed_fields`
  (field → callable(row)), `required_fields`, then `validator(row)`
  returning `None`/`True`, a replacement dict, `False`, a message or
  list of messages, or raising `ValidationError`/`ValueError`.
  Converter/computed/validator failures become row errors, not crashes;
  malformed NDJSON lines and non-object rows are row errors too.
- Report: `ValidationReport` (alias `ImportResult`) with
  `total/valid/invalid/imported/skipped_rows`, `dry_run`, `truncated`
  (via `max_errors`), `errors` (`RowError(row_number, messages, row)`),
  `rows`, `ok`, `summary()`, `to_dict()`, `write_error_csv(dest)`.
  Row numbers are source positions: CSV line (header = 1), NDJSON line,
  JSON index + 1. Blank NDJSON lines are skipped and counted.
- Chunking: `on_row(row)` per valid row and `on_chunk(rows)` every
  `chunk_size` rows plus a final partial chunk; neither fires in
  `dry_run`. Callback exceptions propagate.
- Export: `export_csv` / `export_json` / `export_ndjson` /
  `export_data(rows, dest, format)` accept any iterable (generators
  included) and a path or text/binary file-like destination;
  `StreamingExporter(dest, format, ...)` writes row by row
  (`write_row` / `write_rows` / `close`, context manager). `columns`
  selects/orders fields (names or `(field, header)` pairs), `mapping`
  renames headers, `bom=True` for Excel CSV. Dates, `Decimal`, `UUID`,
  `Path`, sets, bytes (base64) and dataclasses serialize in JSON;
  nested CSV values become JSON text. `export_error_rows(report, dest)`
  writes the error-rows CSV directly.

Limits: JSON import is whole-document (no streaming parser in stdlib);
no schema inference or type guessing beyond explicit `converters`;
CSV headers must be unique; a single validator only (compose in your
callback); no compression or remote sources — pass an open file-like.
