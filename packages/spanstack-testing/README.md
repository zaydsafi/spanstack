# spanstack-testing

Testing helpers for Spanstack apps. Stdlib-only except the re-exported
`TestClient` (which already exists in `spanstack_http` — wrapped here,
not duplicated; imported lazily so the rest works without it).

```python
from spanstack_testing import (
    Factory,
    FakerLite,
    RefreshDatabase,
    TestClient,
    assert_json_contains,
    assert_snapshot,
    assert_status,
    sqlite_memory,
    transaction_rollback,
)

fake = FakerLite(seed=42)  # deterministic: name/email/word/
fake.name()
fake.email()
fake.sentence()
fake.uuid4()
fake.integer(1, 10)
fake.date()  # also date_between, datetime, slug


class UserFactory(Factory):
    model = User

    def definition(self):
        n = self.next_sequence()
        return {"name": self.faker.name(), "email": f"user{n}@example.test"}

    states = {"admin": {"is_admin": True}}


factory = UserFactory(persist=db.add)  # create() requires a callback
admin = factory.state("admin").create()  # make()/make_many() don't persist

assert_snapshot(payload, "user_response", snapshot_dir="tests/__snapshots__")
# Missing/mismatched snapshots fail; refresh with
# SPANSTACK_UPDATE_SNAPSHOTS=1. JSON for data, text for str/bytes.

with sqlite_memory("CREATE TABLE t (id INTEGER)") as db:
    ...
with RefreshDatabase(schema_sql) as db:
    ...  # fresh, dropped after
with transaction_rollback(db):
    ...  # always rolled back

client = TestClient(app)  # from spanstack_http
response = client.get("/users/1")
assert_status(response, 200)
assert_json_contains(response, {"user": {"id": 1}})  # recursive subset
```

Notes:

- `Factory.create()` without `persist=` raises instead of silently
  behaving like `make()`. Sequences live on the factory instance
  (shared with `state()` clones) — reuse one instance for continuity.
- DB helpers are SQLite-specific (`sqlite_master`, savepoints) and say
  so; `transaction_rollback` nests via savepoint inside an open
  transaction.
- Response assertions are duck-typed (`status_code`/`status`,
  `json()`/`json`/raw body, dict or Headers-like headers).
