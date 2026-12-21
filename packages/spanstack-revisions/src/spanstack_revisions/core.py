"""Model versioning: snapshots, diffs, restore, blame and retention.

A *revision* is an immutable snapshot of one entity's record (a ``dict``)
at a point in time, with an auto-assigned per-entity version number,
author, timestamp and message.  Snapshots are deep-copied on the way in
and on the way out, so mutating a caller's dict — or a returned
snapshot — never corrupts the store.
"""

from __future__ import annotations

import copy
import difflib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .models import MISSING, Revision, RevisionError, RevisionNotFoundError, ensure_utc
from .store import InMemoryRevisionStore, RevisionStore


@dataclass(frozen=True)
class FieldChange:
    """One field-level change; ``old``/``new`` are ``MISSING`` when absent."""

    field: str
    kind: str  # "added" | "removed" | "changed"
    old: Any = MISSING
    new: Any = MISSING

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "kind": self.kind}
        if self.old is not MISSING:
            out["old"] = copy.deepcopy(self.old)
        if self.new is not MISSING:
            out["new"] = copy.deepcopy(self.new)
        return out


@dataclass(frozen=True)
class Diff:
    """Field-level diff between two snapshots (dotted paths for nested dicts)."""

    changes: tuple[FieldChange, ...] = ()

    @property
    def added(self) -> dict[str, Any]:
        return {c.field: copy.deepcopy(c.new) for c in self.changes if c.kind == "added"}

    @property
    def removed(self) -> dict[str, Any]:
        return {c.field: copy.deepcopy(c.old) for c in self.changes if c.kind == "removed"}

    @property
    def changed(self) -> dict[str, tuple[Any, Any]]:
        """field -> (old, new) for fields present in both with new values."""
        return {
            c.field: (copy.deepcopy(c.old), copy.deepcopy(c.new))
            for c in self.changes
            if c.kind == "changed"
        }

    @property
    def is_empty(self) -> bool:
        return not self.changes

    def __bool__(self) -> bool:
        return bool(self.changes)

    def __len__(self) -> int:
        return len(self.changes)

    def to_dict(self) -> dict[str, Any]:
        return {"changes": [c.to_dict() for c in self.changes]}


def diff_records(old: Mapping[str, Any], new: Mapping[str, Any]) -> Diff:
    """Diff two record dicts.

    Nested dicts are compared recursively with dotted field paths
    (``address.city``); every other value (including lists) is compared
    as a whole.  Values in the result are deep copies.
    """
    changes: list[FieldChange] = []
    _diff_into("", dict(old), dict(new), changes)
    changes.sort(key=lambda c: c.field)
    return Diff(tuple(changes))


def _diff_into(prefix: str, old: dict, new: dict, out: list[FieldChange]) -> None:
    for key in old.keys() | new.keys():
        path = f"{prefix}{key}"
        if key not in old:
            out.append(FieldChange(path, "added", MISSING, copy.deepcopy(new[key])))
        elif key not in new:
            out.append(FieldChange(path, "removed", copy.deepcopy(old[key]), MISSING))
        elif isinstance(old[key], dict) and isinstance(new[key], dict):
            _diff_into(f"{path}.", old[key], new[key], out)
        elif old[key] != new[key]:
            out.append(
                FieldChange(path, "changed", copy.deepcopy(old[key]), copy.deepcopy(new[key]))
            )


def text_diff(
    old_text: str,
    new_text: str,
    *,
    from_label: str = "before",
    to_label: str = "after",
    context: int = 3,
) -> str:
    """Unified diff of two texts (``difflib``); empty string when identical."""
    if old_text == new_text:
        return ""
    lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=from_label,
        tofile=to_label,
        n=context,
    )
    return "".join(lines)


@dataclass(frozen=True)
class BlameEntry:
    """Who last touched a field, in which version, and to what value."""

    field: str
    version: int
    author: str | None
    timestamp: datetime
    value: Any = MISSING  # MISSING when the field was removed
    message: str | None = None

    @property
    def removed(self) -> bool:
        return self.value is MISSING

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "field": self.field,
            "version": self.version,
            "author": self.author,
            "timestamp": ensure_utc(self.timestamp).isoformat(),
            "message": self.message,
            "removed": self.removed,
        }
        if not self.removed:
            out["value"] = copy.deepcopy(self.value)
        return out


@dataclass(frozen=True)
class FieldHistoryEntry:
    """One appearance/change/removal of a field across versions."""

    field: str
    version: int
    kind: str  # "added" | "changed" | "removed"
    old: Any
    new: Any
    author: str | None
    timestamp: datetime
    message: str | None = None


@dataclass(frozen=True)
class RetentionPolicy:
    """How much history to keep.

    A revision survives pruning when it is among the ``keep_last``
    newest versions *or* younger than ``keep_days`` days (either rule
    alone protects it).  The latest version is always kept, so pruning
    can never delete the current state or cause version reuse.
    """

    keep_last: int | None = None
    keep_days: float | None = None

    def __post_init__(self) -> None:
        if self.keep_last is None and self.keep_days is None:
            raise ValueError("RetentionPolicy needs keep_last and/or keep_days")
        if self.keep_last is not None and self.keep_last < 1:
            raise ValueError("keep_last must be >= 1")
        if self.keep_days is not None and self.keep_days <= 0:
            raise ValueError("keep_days must be > 0")

    def survivors(self, revisions: list[Revision], *, now: datetime) -> set[int]:
        """Versions to keep from ``revisions`` (any order)."""
        if not revisions:
            return set()
        ordered = sorted(revisions, key=lambda r: r.version)
        keep = {ordered[-1].version}
        if self.keep_last is not None:
            keep.update(r.version for r in ordered[-self.keep_last :])
        if self.keep_days is not None:
            cutoff = ensure_utc(now) - timedelta(days=self.keep_days)
            keep.update(r.version for r in ordered if ensure_utc(r.timestamp) >= cutoff)
        return keep


@dataclass(frozen=True)
class PruneResult:
    entity_type: str
    entity_id: str
    removed_versions: tuple[int, ...] = ()

    @property
    def removed(self) -> int:
        return len(self.removed_versions)


def _lookup(data: Mapping[str, Any], field_path: str) -> Any:
    """Value at a dotted path, or MISSING. Keys containing dots are not
    addressable this way (they still diff at top level)."""
    current: Any = data
    for part in field_path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return MISSING
        current = current[part]
    return current


class Revisions:
    """Facade over a revision store: record, diff, restore, blame, prune.

    ``clock`` is injectable for tests.  When ``retention`` is given it is
    applied to the entity after every :meth:`record`.
    """

    def __init__(
        self,
        store: RevisionStore | None = None,
        *,
        retention: RetentionPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store: RevisionStore = store if store is not None else InMemoryRevisionStore()
        self.retention = retention
        self._clock = clock or (lambda: datetime.now(UTC))

    # -- recording -----------------------------------------------------
    def record(
        self,
        entity_type: str,
        entity_id: str | int,
        data: Mapping[str, Any],
        *,
        author: str | None = None,
        message: str | None = None,
        timestamp: datetime | None = None,
    ) -> Revision:
        """Snapshot ``data`` as the entity's next version (deep-copied)."""
        revision = self._append(
            entity_type, entity_id, data, author, message, timestamp, restored_from=None
        )
        if self.retention is not None:
            self.prune(entity_type, entity_id)
        return revision

    # ``snapshot`` reads better at some call sites; same operation.
    snapshot = record

    def _append(
        self,
        entity_type: str,
        entity_id: str | int,
        data: Mapping[str, Any],
        author: str | None,
        message: str | None,
        timestamp: datetime | None,
        restored_from: int | None,
    ) -> Revision:
        entity_type, entity_id = _validate_entity(entity_type, entity_id)
        if not isinstance(data, Mapping):
            raise RevisionError(f"record data must be a dict, got {type(data).__name__}")
        stamp = ensure_utc(timestamp) if timestamp is not None else ensure_utc(self._clock())
        return self.store.append(
            entity_type=entity_type,
            entity_id=entity_id,
            data=copy.deepcopy(dict(data)),
            author=author,
            message=message,
            timestamp=stamp,
            restored_from=restored_from,
        )

    # -- reading -------------------------------------------------------
    def get(self, entity_type: str, entity_id: str | int, version: int) -> Revision:
        entity_type, entity_id = _validate_entity(entity_type, entity_id)
        revision = self.store.get(entity_type, entity_id, version)
        if revision is None:
            raise RevisionNotFoundError(
                f"no revision {entity_type}/{entity_id} v{version} "
                "(unknown entity/version, or pruned)"
            )
        return revision

    def latest(self, entity_type: str, entity_id: str | int) -> Revision:
        entity_type, entity_id = _validate_entity(entity_type, entity_id)
        revision = self.store.latest(entity_type, entity_id)
        if revision is None:
            raise RevisionNotFoundError(f"no revisions for {entity_type}/{entity_id}")
        return revision

    def current(self, entity_type: str, entity_id: str | int) -> dict[str, Any]:
        """Deep copy of the latest snapshot's data."""
        return self.latest(entity_type, entity_id).snapshot()

    def count(self, entity_type: str, entity_id: str | int) -> int:
        entity_type, entity_id = _validate_entity(entity_type, entity_id)
        return self.store.count(entity_type, entity_id)

    def entities(self, entity_type: str | None = None) -> list[tuple[str, str]]:
        """All (entity_type, entity_id) pairs with at least one revision."""
        return self.store.entities(entity_type)

    def history(
        self,
        entity_type: str,
        entity_id: str | int,
        *,
        limit: int | None = None,
        offset: int = 0,
        descending: bool = True,
    ) -> list[Revision]:
        """Revision history, newest first by default, paginated."""
        if limit is not None and limit < 0:
            raise ValueError("limit must be >= 0")
        if offset < 0:
            raise ValueError("offset must be >= 0")
        entity_type, entity_id = _validate_entity(entity_type, entity_id)
        rows = self.store.list_revisions(entity_type, entity_id, descending=descending)
        if offset:
            rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return rows

    # -- diff / restore --------------------------------------------------
    def diff(
        self,
        entity_type: str,
        entity_id: str | int,
        from_version: int,
        to_version: int | None = None,
    ) -> Diff:
        """Field diff from ``from_version`` to ``to_version`` (default latest)."""
        before = self.get(entity_type, entity_id, from_version)
        after = (
            self.latest(entity_type, entity_id)
            if to_version is None
            else self.get(entity_type, entity_id, to_version)
        )
        return diff_records(before.data, after.data)

    def diff_text(
        self,
        entity_type: str,
        entity_id: str | int,
        field: str,
        from_version: int,
        to_version: int | None = None,
    ) -> str:
        """Unified text diff of one (string) field between two versions.

        A missing field is treated as empty text; a non-string value is
        stringified.  Labels name the versions.
        """
        before = self.get(entity_type, entity_id, from_version)
        after = (
            self.latest(entity_type, entity_id)
            if to_version is None
            else self.get(entity_type, entity_id, to_version)
        )
        return text_diff(
            _as_text(_lookup(before.data, field)),
            _as_text(_lookup(after.data, field)),
            from_label=f"{field} v{before.version}",
            to_label=f"{field} v{after.version}",
        )

    def restore(
        self,
        entity_type: str,
        entity_id: str | int,
        version: int,
        *,
        author: str | None = None,
        message: str | None = None,
        timestamp: datetime | None = None,
    ) -> Revision:
        """Restore an old snapshot as a *new* revision (history is kept).

        The new revision's ``restored_from`` records the source version;
        the default message is ``"Restore v<version>"``.
        """
        source = self.get(entity_type, entity_id, version)
        return self._append(
            entity_type,
            entity_id,
            source.data,
            author,
            message if message is not None else f"Restore v{version}",
            timestamp,
            restored_from=version,
        )

    # -- blame / field history -------------------------------------------
    def blame(
        self, entity_type: str, entity_id: str | int, field: str | None = None
    ) -> BlameEntry | dict[str, BlameEntry]:
        """Who last changed a field (or every top-level field ever seen).

        With ``field`` (dotted paths allowed) returns one
        :class:`BlameEntry`; without, a dict field -> entry covering
        every top-level field that ever appeared, including removed
        ones (``entry.removed``).  Raises if the entity/field is unknown.
        """
        rows = self.history(entity_type, entity_id, descending=False)
        if not rows:
            raise RevisionNotFoundError(f"no revisions for {entity_type}/{entity_id}")
        if field is not None:
            entry = self._blame_field(rows, field)
            if entry is None:
                raise RevisionNotFoundError(
                    f"field {field!r} never appeared in {entity_type}/{entity_id}"
                )
            return entry
        fields: list[str] = []
        for revision in rows:
            for key in revision.data:
                if key not in fields:
                    fields.append(key)
        result: dict[str, BlameEntry] = {}
        for name in fields:
            entry = self._blame_field(rows, name)
            if entry is not None:  # always true: the field appeared somewhere
                result[name] = entry
        return result

    def _blame_field(self, rows: list[Revision], field: str) -> BlameEntry | None:
        entry: BlameEntry | None = None
        previous: Any = MISSING
        for revision in rows:
            value = _lookup(revision.data, field)
            if value is MISSING and previous is MISSING:
                continue
            if value is not MISSING and previous is not MISSING and value == previous:
                continue
            entry = BlameEntry(
                field=field,
                version=revision.version,
                author=revision.author,
                timestamp=revision.timestamp,
                value=copy.deepcopy(value),
                message=revision.message,
            )
            previous = value
        return entry

    def field_history(
        self, entity_type: str, entity_id: str | int, field: str
    ) -> list[FieldHistoryEntry]:
        """Every add/change/removal of ``field``, oldest first."""
        rows = self.history(entity_type, entity_id, descending=False)
        entries: list[FieldHistoryEntry] = []
        previous: Any = MISSING
        for revision in rows:
            value = _lookup(revision.data, field)
            if value is MISSING and previous is MISSING:
                continue
            if value is not MISSING and previous is not MISSING and value == previous:
                continue
            kind = "added" if previous is MISSING else "removed" if value is MISSING else "changed"
            entries.append(
                FieldHistoryEntry(
                    field=field,
                    version=revision.version,
                    kind=kind,
                    old=copy.deepcopy(previous),
                    new=copy.deepcopy(value),
                    author=revision.author,
                    timestamp=revision.timestamp,
                    message=revision.message,
                )
            )
            previous = value
        return entries

    # -- retention ---------------------------------------------------------
    def prune(
        self,
        entity_type: str | None = None,
        entity_id: str | int | None = None,
        *,
        policy: RetentionPolicy | None = None,
        now: datetime | None = None,
    ) -> list[PruneResult]:
        """Apply a retention policy to one entity, one type, or everything.

        Uses the constructor ``retention`` when ``policy`` is omitted.
        Returns one :class:`PruneResult` per entity examined.
        """
        effective = policy if policy is not None else self.retention
        if effective is None:
            raise RevisionError("prune() needs a policy (argument or constructor retention)")
        moment = ensure_utc(now) if now is not None else ensure_utc(self._clock())
        if entity_type is not None and entity_id is not None:
            targets = [_validate_entity(entity_type, entity_id)]
        elif entity_id is not None:
            raise ValueError("entity_id requires entity_type")
        else:
            targets = self.store.entities(entity_type)
        results: list[PruneResult] = []
        for etype, eid in targets:
            rows = self.store.list_revisions(etype, eid, descending=False)
            keep = effective.survivors(rows, now=moment)
            doomed = tuple(r.version for r in rows if r.version not in keep)
            if doomed:
                self.store.delete(etype, eid, doomed)
            results.append(PruneResult(etype, eid, doomed))
        return results


def _validate_entity(entity_type: str, entity_id: str | int) -> tuple[str, str]:
    etype = str(entity_type).strip()
    eid = str(entity_id).strip()
    if not etype:
        raise RevisionError("entity_type must be non-empty")
    if not eid:
        raise RevisionError("entity_id must be non-empty")
    return etype, eid


def _as_text(value: Any) -> str:
    if value is MISSING or value is None:
        return ""
    return value if isinstance(value, str) else str(value)


__all__ = [
    "MISSING",
    "BlameEntry",
    "Diff",
    "FieldChange",
    "FieldHistoryEntry",
    "PruneResult",
    "RetentionPolicy",
    "Revision",
    "RevisionError",
    "RevisionNotFoundError",
    "Revisions",
    "diff_records",
    "ensure_utc",
    "text_diff",
]
