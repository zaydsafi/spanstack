# Kanban (`spanstack-kanban`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Kanban primitives for Spanstack: boards/lists/cards, drag-order with
fractional indexing, labels, assignees, due dates, checklists, per-list WIP
limits, archiving, an append-only activity log and board stats. Stdlib only,
in-memory, no network, no wall clock — every "now" is injected.

```python
from datetime import UTC, datetime

from spanstack_kanban import Kanban

kanban = Kanban()
board = kanban.create_board("Roadmap")
todo = board.create_list("To do")
doing = board.create_list("Doing", wip_limit=2)
done = board.create_list("Done")

bug = board.create_label("Bug", color="red")
card = board.add_card(todo.id, "Fix crash", label_ids=[bug.id], assignees=["sara"])
board.add_card(todo.id, "Write docs")

board.move_card(card.id, doing.id, index=0)  # drag across lists
board.move_card(card.id, doing.id)  # reorder within a list

checklist = board.add_checklist(card.id, "Steps")
item = board.add_checklist_item(card.id, checklist.id, "Reproduce")
board.toggle_checklist_item(card.id, checklist.id, item.id)
checklist.progress  # 100.0

board.set_due_date(card.id, datetime(2026, 12, 20, tzinfo=UTC))
board.overdue_cards(datetime(2026, 12, 21, tzinfo=UTC))  # [card]
board.stats(now=datetime(2026, 12, 21, tzinfo=UTC))
board.activity(card_id=card.id)  # created, moved, ...
```

## Fractional indexing

Lists and cards carry float `position`s, initially spaced `STEP` (1024)
apart. Inserting/moving between two neighbours takes the midpoint, so a
drag touches one card. Repeated inserts between the same neighbours halve
the gap; when it drops below `MIN_GAP` (1e-9) precision is exhausted and
the target list is automatically rebalanced to even `STEP` spacing (order
preserved) before the insert lands. `board.rebalance_list(list_id)` does
this explicitly. Positions accept `index=`, `before_id=` or `after_id=`
(at most one; default is append).

## Pieces

- `Kanban`: workspace of boards (`create_board` / `get_board` / `boards` /
  `archive_board`). A standalone `Board(name)` also works. Archived boards
  refuse list/card creation and moves.
- Lists: create/rename/move/archive; `wip_limit` (int >= 1 or `None`) is
  enforced on add, move-in and unarchive — violations raise
  `WipLimitExceededError` and change nothing. Reordering inside a full
  list is allowed; setting a limit below the current count is allowed and
  blocks new entries until the list drains.
- Cards: title/description, labels (board-level, duplicate names refused
  case-folded), assignees (a set of ids), due date (`date` = end of that
  day, or timezone-aware `datetime`; naive datetimes rejected), checklists
  with per-checklist and per-card `checklist_progress` percent (empty =
  0.0), archive/unarchive (unarchiving re-enters at the end of its list).
- Queries: `cards(list_id=None, assignee=, label_id=)`, `overdue_cards(now)`
  with injected `now`, `activity(card_id=/list_id=/kind=)`, `stats(now=)`
  (per-list counts, overdue count or `None` without `now`, checklist and
  assignee/label counts over active cards).
- Names/titles are arbitrary Unicode, stripped but never case-mangled.

## Honest limits

- In-memory only: no persistence, no multi-process/multi-user sync, no
  real-time collaboration or conflict resolution — concurrent drags in two
  processes will not merge. One lock per board guards threads in-process.
- Returned dataclasses are live views; mutate through `Board` methods or
  ordering/WIP/activity invariants can be broken by direct field writes.
- No deletion (archive only), no card dependencies, comments, attachments,
  custom fields, swimlanes, or board templates.
- IDs are sequential per board (`card-1`, …), not globally unique across
  boards/workspaces; prefix with the board id if you store them elsewhere.
- Activity entries record actor/detail only as supplied; there is no undo.
