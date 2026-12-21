# Revisions (`spanstack-revisions`)

Status: **TESTED (whole-record snapshots, linear history)** (0.18.0-alpha). Package README is the source; mirrored here.

Model versioning for Spanstack: snapshot dict records per entity with
auto version numbers, diffs, restore, blame and retention. Stdlib-only.

```python
from spanstack_revisions import RetentionPolicy, Revisions, SQLiteRevisionStore

revisions = Revisions(
    SQLiteRevisionStore("revisions.db"),  # or in-memory by default
    retention=RetentionPolicy(keep_last=50),  # optional auto-prune
)
revisions.record("post", 42, {"title": "Hello", "body": "v1"}, author="ada", message="create")
revisions.record("post", 42, {"title": "Hello!", "body": "v1\nmore"}, author="bob", message="edit")

revisions.current("post", 42)  # latest snapshot (deep copy)
revisions.history("post", 42, limit=10)  # newest first, paginated
diff = revisions.diff("post", 42, 1, 2)  # .added / .removed / .changed
print(revisions.diff_text("post", 42, "body", 1, 2))  # unified diff
revisions.blame("post", 42, "title")  # who changed it, when, to what
revisions.blame("post", 42)  # every field ever seen
revisions.field_history("post", 42, "title")
revisions.restore("post", 42, 1, author="ada")  # new version, history kept
revisions.prune(policy=RetentionPolicy(keep_days=90))
```

- **Snapshots**: `record(entity_type, entity_id, data, author=, message=,
  timestamp=)` assigns the next per-entity version (1, 2, 3, …; numbers
  are never reused, even after pruning). Data is deep-copied in and
  out — mutating your dict or a returned snapshot never corrupts the
  store. `entity_id` may be `int` or `str` (stored as `str`).
- **Diffs**: `diff(...)` / `diff_records(old, new)` give added/removed/
  changed fields; nested dicts diff recursively with dotted paths
  (`address.city`), lists and other values compare as a whole.
  `diff_text(...)` / `text_diff(old, new)` produce a `difflib` unified
  diff for text fields.
- **Restore** never rewrites history: it appends the old snapshot as a
  new revision with `restored_from` set.
- **Blame/history**: `blame(entity, field)` (dotted paths allowed) and
  `blame(entity)` for all top-level fields, including removed ones;
  `field_history` lists every add/change/removal of a field;
  `history(limit=, offset=, descending=)` paginates.
- **Retention**: `RetentionPolicy(keep_last=N, keep_days=D)` — a
  revision survives if either rule protects it, and the latest version
  is always kept. Apply via constructor (auto-prune on record) or
  `prune(entity_type?, entity_id?, policy=)` for one entity, one type,
  or everything.
- **Stores**: `InMemoryRevisionStore` (default, any deep-copyable data)
  and `SQLiteRevisionStore(path)` (data must be JSON-serializable)
  behind the `RevisionStore` protocol.

Limits: snapshots are whole records (no delta storage, so large
records × many versions cost disk); no branching/merging — history is
linear per entity; blame scans the entity's full history in memory
(prune or paginate for very long histories); field paths use dots, so
keys literally containing dots diff at top level but are not
addressable via blame/field_history; SQLite writers in other processes
contend on the database lock.
