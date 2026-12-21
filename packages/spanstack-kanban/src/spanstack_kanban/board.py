"""Boards, lists and cards with fractional-index drag ordering.

Global-first: names/titles are arbitrary Unicode (only stripped, never
case-mangled for display), due dates accept a plain ``date`` (due end of
that day, in whatever timezone the caller means) or a timezone-aware
``datetime`` (naive datetimes are rejected rather than guessed), and
"overdue" always takes an injected ``now`` -- nothing reads the wall clock.

State is in-memory, guarded by one lock per board. Returned dataclasses are
live views: treat their fields as read-only and mutate through ``Board``
methods so WIP limits, ordering and the activity log stay consistent.
"""

from __future__ import annotations

import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .errors import (
    ArchivedError,
    DuplicateLabelError,
    InvalidKanbanError,
    InvalidPositionError,
    UnknownBoardError,
    UnknownCardError,
    UnknownLabelError,
    UnknownListError,
    WipLimitExceededError,
)
from .ordering import position_between, rebalanced_positions

_UNSET = object()


def _require_text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidKanbanError(f"{what} must be a non-empty string, got {value!r}")
    return value.strip()


def _require_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidKanbanError(f"{what} must be a non-empty string id, got {value!r}")
    return value


def _check_moment(value: Any, what: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise InvalidKanbanError(f"{what} must be a timezone-aware datetime or None")
    return value


def _check_due(value: Any) -> date | datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _check_moment(value, "due_at")
    if isinstance(value, date):
        return value
    raise InvalidKanbanError(f"due_at must be a date, aware datetime or None, got {value!r}")


def _is_overdue(due: date | datetime, now: date | datetime) -> bool:
    """Date dues are overdue only once the whole due day has passed."""
    if isinstance(due, datetime) and isinstance(now, datetime):
        return due < now
    due_day = due.date() if isinstance(due, datetime) else due
    now_day = now.date() if isinstance(now, datetime) else now
    return due_day < now_day


@dataclass
class Label:
    id: str
    name: str
    color: str = ""


@dataclass
class ChecklistItem:
    id: str
    text: str
    done: bool = False


@dataclass
class Checklist:
    id: str
    title: str
    items: list[ChecklistItem] = field(default_factory=list)

    @property
    def progress(self) -> float:
        """Percent done, 0.0-100.0; an empty checklist is 0.0 (not 100)."""
        if not self.items:
            return 0.0
        return 100.0 * sum(1 for item in self.items if item.done) / len(self.items)


@dataclass
class BoardList:
    id: str
    board_id: str
    name: str
    position: float
    wip_limit: int | None = None
    archived: bool = False


@dataclass
class Card:
    id: str
    board_id: str
    list_id: str
    title: str
    position: float
    description: str = ""
    label_ids: set[str] = field(default_factory=set)
    assignees: set[str] = field(default_factory=set)
    due_at: date | datetime | None = None
    checklists: list[Checklist] = field(default_factory=list)
    archived: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def checklist_progress(self) -> float:
        """Percent of all checklist items done; no items means 0.0."""
        total = sum(len(checklist.items) for checklist in self.checklists)
        if total == 0:
            return 0.0
        done = sum(1 for c in self.checklists for item in c.items if item.done)
        return 100.0 * done / total

    def is_overdue(self, now: date | datetime) -> bool:
        if self.due_at is None or self.archived:
            return False
        if isinstance(now, datetime):
            _check_moment(now, "now")
        elif not isinstance(now, date):
            raise InvalidKanbanError(f"now must be a date or aware datetime, got {now!r}")
        return _is_overdue(self.due_at, now)


@dataclass(frozen=True)
class ActivityEntry:
    seq: int
    kind: str
    board_id: str
    list_id: str | None = None
    card_id: str | None = None
    actor: str | None = None
    detail: str = ""
    at: datetime | None = None


@dataclass(frozen=True)
class BoardStats:
    board_id: str
    total_lists: int
    active_lists: int
    archived_lists: int
    total_cards: int
    active_cards: int
    archived_cards: int
    cards_per_list: dict[str, int]  # active cards, keyed by active list id
    overdue_cards: int | None  # None when no ``now`` was injected
    checklist_items: int
    checklist_done: int
    assignee_counts: dict[str, int]  # active cards per assignee
    label_counts: dict[str, int]  # active cards per label id


class Board:
    """One board: ordered lists, ordered cards, labels, activity log."""

    def __init__(self, name: str, *, board_id: str = "board-1") -> None:
        self.id = _require_id(board_id, "board_id")
        self.name = _require_text(name, "board name")
        self.archived = False
        self._lists: dict[str, BoardList] = {}
        self._cards: dict[str, Card] = {}
        self._labels: dict[str, Label] = {}
        self._activity: list[ActivityEntry] = []
        self._counters: Counter[str] = Counter()
        self._lock = threading.RLock()
        self._log("board_created", detail=self.name)

    # -- internals ---------------------------------------------------------
    def _next_id(self, prefix: str) -> str:
        self._counters[prefix] += 1
        return f"{prefix}-{self._counters[prefix]}"

    def _log(self, kind, *, list_id=None, card_id=None, actor=None, detail="", at=None):
        self._activity.append(
            ActivityEntry(
                seq=len(self._activity) + 1,
                kind=kind,
                board_id=self.id,
                list_id=list_id,
                card_id=card_id,
                actor=actor,
                detail=detail,
                at=_check_moment(at, "now"),
            )
        )

    def _require_open(self) -> None:
        if self.archived:
            raise ArchivedError(f"board {self.id!r} is archived")

    def _sorted_lists(self, include_archived: bool = False) -> list[BoardList]:
        items = [lst for lst in self._lists.values() if include_archived or not lst.archived]
        return sorted(items, key=lambda lst: (lst.position, lst.id))

    def _sorted_cards(self, list_id: str, include_archived: bool = False) -> list[Card]:
        items = [
            card
            for card in self._cards.values()
            if card.list_id == list_id and (include_archived or not card.archived)
        ]
        return sorted(items, key=lambda card: (card.position, card.id))

    def _place(self, items, *, before_id, after_id, index, exclude_id=None) -> float:
        """Fractional position in ``items`` (already sorted), rebalancing if needed.

        ``items`` excludes archived entries; on precision exhaustion every
        item in it is respaced (order preserved) before retrying once.
        """
        chosen = [s for s in (before_id, after_id, index) if s is not None]
        if len(chosen) > 1:
            raise InvalidPositionError("pass at most one of before_id, after_id, index")
        pool = [item for item in items if item.id != exclude_id]
        ids = [item.id for item in pool]
        if before_id is not None:
            if before_id not in ids:
                raise InvalidPositionError(f"before_id {before_id!r} is not in the target")
            slot = ids.index(before_id)
        elif after_id is not None:
            if after_id not in ids:
                raise InvalidPositionError(f"after_id {after_id!r} is not in the target")
            slot = ids.index(after_id) + 1
        elif index is not None:
            if isinstance(index, bool) or not isinstance(index, int):
                raise InvalidPositionError(f"index must be an int, got {index!r}")
            if not 0 <= index <= len(pool):
                raise InvalidPositionError(f"index {index} out of range 0..{len(pool)}")
            slot = index
        else:
            slot = len(pool)

        def neighbours() -> tuple[float | None, float | None]:
            before = pool[slot - 1].position if slot > 0 else None
            after = pool[slot].position if slot < len(pool) else None
            return before, after

        position = position_between(*neighbours())
        if position is None:  # precision exhausted: respace, then retry
            for item, fresh in zip(items, rebalanced_positions(len(items)), strict=True):
                item.position = fresh
            position = position_between(*neighbours())
            assert position is not None  # fresh STEP gaps always fit a midpoint
        return position

    def _check_wip(self, board_list: BoardList, *, adding: int = 1) -> None:
        if board_list.wip_limit is None:
            return
        current = len(self._sorted_cards(board_list.id))
        if current + adding > board_list.wip_limit:
            raise WipLimitExceededError(
                f"list {board_list.id!r} WIP limit {board_list.wip_limit} reached "
                f"({current} active cards)"
            )

    # -- lists -------------------------------------------------------------
    def create_list(
        self,
        name: str,
        *,
        wip_limit: int | None = None,
        before_id: str | None = None,
        after_id: str | None = None,
        index: int | None = None,
        actor: str | None = None,
        now: datetime | None = None,
    ) -> BoardList:
        with self._lock:
            self._require_open()
            clean = _require_text(name, "list name")
            limit = self._validate_wip(wip_limit)
            position = self._place(
                self._sorted_lists(), before_id=before_id, after_id=after_id, index=index
            )
            board_list = BoardList(
                id=self._next_id("list"),
                board_id=self.id,
                name=clean,
                position=position,
                wip_limit=limit,
            )
            self._lists[board_list.id] = board_list
            self._log("list_created", list_id=board_list.id, actor=actor, detail=clean, at=now)
            return board_list

    @staticmethod
    def _validate_wip(wip_limit: int | None) -> int | None:
        if wip_limit is None:
            return None
        if isinstance(wip_limit, bool) or not isinstance(wip_limit, int) or wip_limit < 1:
            raise InvalidKanbanError(f"wip_limit must be an int >= 1 or None, got {wip_limit!r}")
        return wip_limit

    def get_list(self, list_id: str) -> BoardList:
        try:
            return self._lists[list_id]
        except KeyError:
            raise UnknownListError(list_id) from None

    def find_list_by_name(self, name: str) -> BoardList | None:
        folded = _require_text(name, "list name").casefold()
        for board_list in self._sorted_lists(include_archived=True):
            if board_list.name.casefold() == folded:
                return board_list
        return None

    def lists(self, *, include_archived: bool = False) -> list[BoardList]:
        return self._sorted_lists(include_archived)

    def rename_list(self, list_id: str, name: str, *, actor=None, now=None) -> BoardList:
        with self._lock:
            board_list = self.get_list(list_id)
            board_list.name = _require_text(name, "list name")
            self._log("list_renamed", list_id=list_id, actor=actor, detail=board_list.name, at=now)
            return board_list

    def set_wip_limit(self, list_id: str, wip_limit: int | None, *, actor=None, now=None):
        """Set/clear a WIP limit. A limit below the current count is allowed;
        it then blocks further adds/moves-in until the list drains."""
        with self._lock:
            board_list = self.get_list(list_id)
            board_list.wip_limit = self._validate_wip(wip_limit)
            self._log("wip_limit_set", list_id=list_id, actor=actor, detail=str(wip_limit), at=now)
            return board_list

    def move_list(
        self, list_id: str, *, before_id=None, after_id=None, index=None, actor=None, now=None
    ) -> BoardList:
        with self._lock:
            self._require_open()
            board_list = self.get_list(list_id)
            if board_list.archived:
                raise ArchivedError(f"list {list_id!r} is archived")
            board_list.position = self._place(
                self._sorted_lists(),
                before_id=before_id,
                after_id=after_id,
                index=index,
                exclude_id=list_id,
            )
            self._log("list_moved", list_id=list_id, actor=actor, at=now)
            return board_list

    def archive_list(self, list_id: str, *, actor=None, now=None) -> BoardList:
        """Archive a list; its cards stay attached but hidden from queries."""
        with self._lock:
            board_list = self.get_list(list_id)
            board_list.archived = True
            self._log("list_archived", list_id=list_id, actor=actor, at=now)
            return board_list

    def unarchive_list(self, list_id: str, *, actor=None, now=None) -> BoardList:
        with self._lock:
            board_list = self.get_list(list_id)
            board_list.archived = False
            self._log("list_unarchived", list_id=list_id, actor=actor, at=now)
            return board_list

    def rebalance_list(self, list_id: str, *, actor=None, now=None) -> list[Card]:
        """Respace a list's active cards to even STEP positions, order kept."""
        with self._lock:
            self.get_list(list_id)
            cards = self._sorted_cards(list_id)
            for card, fresh in zip(cards, rebalanced_positions(len(cards)), strict=True):
                card.position = fresh
            self._log("rebalanced", list_id=list_id, actor=actor, at=now)
            return cards

    # -- labels ------------------------------------------------------------
    def create_label(self, name: str, *, color: str = "", actor=None, now=None) -> Label:
        with self._lock:
            self._require_open()
            clean = _require_text(name, "label name")
            if any(label.name.casefold() == clean.casefold() for label in self._labels.values()):
                raise DuplicateLabelError(f"label {clean!r} already exists on this board")
            label = Label(id=self._next_id("label"), name=clean, color=color)
            self._labels[label.id] = label
            self._log("label_created", actor=actor, detail=clean, at=now)
            return label

    def get_label(self, label_id: str) -> Label:
        try:
            return self._labels[label_id]
        except KeyError:
            raise UnknownLabelError(label_id) from None

    def labels(self) -> list[Label]:
        return sorted(self._labels.values(), key=lambda label: label.name.casefold())

    # -- cards -------------------------------------------------------------
    def add_card(
        self,
        list_id: str,
        title: str,
        *,
        description: str = "",
        label_ids: Any = (),
        assignees: Any = (),
        due_at: date | datetime | None = None,
        before_id: str | None = None,
        after_id: str | None = None,
        index: int | None = None,
        actor: str | None = None,
        now: datetime | None = None,
    ) -> Card:
        with self._lock:
            self._require_open()
            board_list = self.get_list(list_id)
            if board_list.archived:
                raise ArchivedError(f"list {list_id!r} is archived")
            clean = _require_text(title, "card title")
            labels = {self.get_label(label_id).id for label_id in label_ids}
            people = {_require_id(person, "assignee") for person in assignees}
            due = _check_due(due_at)
            created = _check_moment(now, "now")
            self._check_wip(board_list)
            position = self._place(
                self._sorted_cards(list_id),
                before_id=before_id,
                after_id=after_id,
                index=index,
            )
            card = Card(
                id=self._next_id("card"),
                board_id=self.id,
                list_id=list_id,
                title=clean,
                position=position,
                description=description,
                label_ids=labels,
                assignees=people,
                due_at=due,
                created_at=created,
                updated_at=created,
            )
            self._cards[card.id] = card
            self._log(
                "card_created", list_id=list_id, card_id=card.id, actor=actor, detail=clean, at=now
            )
            return card

    def get_card(self, card_id: str) -> Card:
        try:
            return self._cards[card_id]
        except KeyError:
            raise UnknownCardError(card_id) from None

    def cards(
        self,
        list_id: str | None = None,
        *,
        include_archived: bool = False,
        assignee: str | None = None,
        label_id: str | None = None,
    ) -> list[Card]:
        """Active cards in board order (list order, then card position).

        Cards in archived lists are hidden unless ``include_archived``.
        """
        if list_id is not None:
            self.get_list(list_id)
            list_ids = [list_id]
        else:
            list_ids = [lst.id for lst in self._sorted_lists(include_archived)]
        result: list[Card] = []
        for current in list_ids:
            result.extend(self._sorted_cards(current, include_archived))
        if assignee is not None:
            result = [card for card in result if assignee in card.assignees]
        if label_id is not None:
            result = [card for card in result if label_id in card.label_ids]
        return result

    def update_card(
        self,
        card_id: str,
        *,
        title=_UNSET,
        description=_UNSET,
        due_at=_UNSET,
        actor=None,
        now=None,
    ) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            if title is not _UNSET:
                card.title = _require_text(title, "card title")
            if description is not _UNSET:
                if not isinstance(description, str):
                    raise InvalidKanbanError("description must be a string")
                card.description = description
            if due_at is not _UNSET:
                card.due_at = _check_due(due_at)
            card.updated_at = _check_moment(now, "now") or card.updated_at
            self._log("card_updated", list_id=card.list_id, card_id=card_id, actor=actor, at=now)
            return card

    def move_card(
        self,
        card_id: str,
        to_list_id: str,
        *,
        before_id: str | None = None,
        after_id: str | None = None,
        index: int | None = None,
        actor: str | None = None,
        now: datetime | None = None,
    ) -> Card:
        """Drag a card within/across lists. Only the moved card's position
        changes (unless precision is exhausted and the target rebalances).
        WIP limits apply when entering a different list, not on reorder."""
        with self._lock:
            self._require_open()
            card = self.get_card(card_id)
            if card.archived:
                raise ArchivedError(f"card {card_id!r} is archived")
            target = self.get_list(to_list_id)
            if target.archived:
                raise ArchivedError(f"list {to_list_id!r} is archived")
            same_list = card.list_id == to_list_id
            if not same_list:
                self._check_wip(target)
            position = self._place(
                self._sorted_cards(to_list_id),
                before_id=before_id,
                after_id=after_id,
                index=index,
                exclude_id=card_id if same_list else None,
            )
            source_id = card.list_id
            card.list_id = to_list_id
            card.position = position
            card.updated_at = _check_moment(now, "now") or card.updated_at
            self._log(
                "card_moved",
                list_id=to_list_id,
                card_id=card_id,
                actor=actor,
                detail=f"{source_id} -> {to_list_id}",
                at=now,
            )
            return card

    def archive_card(self, card_id: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            card.archived = True
            self._log("card_archived", list_id=card.list_id, card_id=card_id, actor=actor, at=now)
            return card

    def unarchive_card(self, card_id: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            if card.archived:
                board_list = self.get_list(card.list_id)
                if board_list.archived:
                    raise ArchivedError(f"list {card.list_id!r} is archived")
                self._check_wip(board_list)
                card.archived = False
                # Re-enter at the end so its stale position cannot collide.
                card.position = self._end_position(card)
            self._log("card_unarchived", list_id=card.list_id, card_id=card_id, actor=actor, at=now)
            return card

    def _end_position(self, card: Card) -> float:
        others = [c for c in self._sorted_cards(card.list_id) if c.id != card.id]
        return position_between(others[-1].position if others else None, None)  # type: ignore[return-value]

    # -- card fields -------------------------------------------------------
    def assign(self, card_id: str, assignee: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            person = _require_id(assignee, "assignee")
            if person not in card.assignees:
                card.assignees.add(person)
                self._log(
                    "assignee_added",
                    list_id=card.list_id,
                    card_id=card_id,
                    actor=actor,
                    detail=person,
                    at=now,
                )
            return card

    def unassign(self, card_id: str, assignee: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            if assignee in card.assignees:
                card.assignees.discard(assignee)
                self._log(
                    "assignee_removed",
                    list_id=card.list_id,
                    card_id=card_id,
                    actor=actor,
                    detail=assignee,
                    at=now,
                )
            return card

    def add_label(self, card_id: str, label_id: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            label = self.get_label(label_id)
            if label.id not in card.label_ids:
                card.label_ids.add(label.id)
                self._log(
                    "label_added",
                    list_id=card.list_id,
                    card_id=card_id,
                    actor=actor,
                    detail=label.name,
                    at=now,
                )
            return card

    def remove_label(self, card_id: str, label_id: str, *, actor=None, now=None) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            label = self.get_label(label_id)
            if label.id in card.label_ids:
                card.label_ids.discard(label.id)
                self._log(
                    "label_removed",
                    list_id=card.list_id,
                    card_id=card_id,
                    actor=actor,
                    detail=label.name,
                    at=now,
                )
            return card

    def set_due_date(
        self, card_id: str, due_at: date | datetime | None, *, actor=None, now=None
    ) -> Card:
        with self._lock:
            card = self.get_card(card_id)
            card.due_at = _check_due(due_at)
            self._log(
                "due_date_set",
                list_id=card.list_id,
                card_id=card_id,
                actor=actor,
                detail=due_at.isoformat() if due_at else "",
                at=now,
            )
            return card

    def overdue_cards(self, now: date | datetime) -> list[Card]:
        """Active cards past due at the injected ``now``, board order."""
        return [card for card in self.cards() if card.is_overdue(now)]

    # -- checklists --------------------------------------------------------
    def _get_checklist(self, card: Card, checklist_id: str) -> Checklist:
        for checklist in card.checklists:
            if checklist.id == checklist_id:
                return checklist
        raise InvalidKanbanError(f"checklist {checklist_id!r} is not on card {card.id!r}")

    def add_checklist(self, card_id: str, title: str, *, actor=None, now=None) -> Checklist:
        with self._lock:
            card = self.get_card(card_id)
            checklist = Checklist(
                id=self._next_id("checklist"), title=_require_text(title, "checklist title")
            )
            card.checklists.append(checklist)
            self._log(
                "checklist_created",
                list_id=card.list_id,
                card_id=card_id,
                actor=actor,
                detail=checklist.title,
                at=now,
            )
            return checklist

    def add_checklist_item(
        self, card_id: str, checklist_id: str, text: str, *, actor=None, now=None
    ) -> ChecklistItem:
        with self._lock:
            card = self.get_card(card_id)
            checklist = self._get_checklist(card, checklist_id)
            item = ChecklistItem(id=self._next_id("item"), text=_require_text(text, "item text"))
            checklist.items.append(item)
            self._log(
                "checklist_item_added",
                list_id=card.list_id,
                card_id=card_id,
                actor=actor,
                detail=item.text,
                at=now,
            )
            return item

    def toggle_checklist_item(
        self,
        card_id: str,
        checklist_id: str,
        item_id: str,
        *,
        done: bool | None = None,
        actor=None,
        now=None,
    ) -> ChecklistItem:
        with self._lock:
            card = self.get_card(card_id)
            checklist = self._get_checklist(card, checklist_id)
            for item in checklist.items:
                if item.id == item_id:
                    item.done = (not item.done) if done is None else bool(done)
                    self._log(
                        "checklist_item_toggled",
                        list_id=card.list_id,
                        card_id=card_id,
                        actor=actor,
                        detail=f"{item.text}: {item.done}",
                        at=now,
                    )
                    return item
            raise InvalidKanbanError(f"item {item_id!r} is not on checklist {checklist_id!r}")

    def remove_checklist_item(
        self, card_id: str, checklist_id: str, item_id: str, *, actor=None, now=None
    ) -> Checklist:
        with self._lock:
            card = self.get_card(card_id)
            checklist = self._get_checklist(card, checklist_id)
            kept = [item for item in checklist.items if item.id != item_id]
            if len(kept) == len(checklist.items):
                raise InvalidKanbanError(f"item {item_id!r} is not on checklist {checklist_id!r}")
            checklist.items = kept
            self._log(
                "checklist_item_removed",
                list_id=card.list_id,
                card_id=card_id,
                actor=actor,
                detail=item_id,
                at=now,
            )
            return checklist

    # -- activity & stats --------------------------------------------------
    def activity(
        self,
        *,
        card_id: str | None = None,
        list_id: str | None = None,
        kind: str | None = None,
    ) -> list[ActivityEntry]:
        """Append-only log, oldest first; filter by card, list and/or kind."""
        entries = self._activity
        if card_id is not None:
            entries = [entry for entry in entries if entry.card_id == card_id]
        if list_id is not None:
            entries = [entry for entry in entries if entry.list_id == list_id]
        if kind is not None:
            entries = [entry for entry in entries if entry.kind == kind]
        return list(entries)

    def stats(self, *, now: date | datetime | None = None) -> BoardStats:
        active = self.cards()
        all_cards = list(self._cards.values())
        assignees: Counter[str] = Counter()
        label_counts: Counter[str] = Counter()
        for card in active:
            assignees.update(card.assignees)
            label_counts.update(card.label_ids)
        return BoardStats(
            board_id=self.id,
            total_lists=len(self._lists),
            active_lists=sum(1 for lst in self._lists.values() if not lst.archived),
            archived_lists=sum(1 for lst in self._lists.values() if lst.archived),
            total_cards=len(all_cards),
            active_cards=len(active),
            # Archived directly or hidden inside an archived list.
            archived_cards=len(all_cards) - len(active),
            cards_per_list={
                lst.id: len(self._sorted_cards(lst.id)) for lst in self._sorted_lists()
            },
            overdue_cards=len(self.overdue_cards(now)) if now is not None else None,
            checklist_items=sum(len(c.items) for card in active for c in card.checklists),
            checklist_done=sum(
                1 for card in active for c in card.checklists for i in c.items if i.done
            ),
            assignee_counts=dict(assignees),
            label_counts=dict(label_counts),
        )


class Kanban:
    """Workspace holding many boards, with sequential board ids."""

    def __init__(self) -> None:
        self._boards: dict[str, Board] = {}
        self._counter = 0
        self._lock = threading.RLock()

    def create_board(self, name: str, *, actor=None, now=None) -> Board:
        with self._lock:
            clean = _require_text(name, "board name")
            _check_moment(now, "now")
            self._counter += 1
            board = Board(clean, board_id=f"board-{self._counter}")
            if actor is not None or now is not None:
                board._log("board_created", actor=actor, detail=clean, at=now)
            self._boards[board.id] = board
            return board

    def get_board(self, board_id: str) -> Board:
        try:
            return self._boards[board_id]
        except KeyError:
            raise UnknownBoardError(board_id) from None

    def boards(self, *, include_archived: bool = False) -> list[Board]:
        return [b for b in self._boards.values() if include_archived or not b.archived]

    def archive_board(self, board_id: str, *, actor=None, now=None) -> Board:
        with self._lock:
            board = self.get_board(board_id)
            board.archived = True
            board._log("board_archived", actor=actor, at=now)
            return board

    def unarchive_board(self, board_id: str, *, actor=None, now=None) -> Board:
        with self._lock:
            board = self.get_board(board_id)
            board.archived = False
            board._log("board_unarchived", actor=actor, at=now)
            return board
