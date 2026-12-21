import itertools
from datetime import UTC, date, datetime, timedelta

import pytest

from spanstack_kanban import (
    STEP,
    ArchivedError,
    Board,
    DuplicateLabelError,
    InvalidKanbanError,
    InvalidPositionError,
    Kanban,
    UnknownCardError,
    UnknownListError,
    WipLimitExceededError,
    position_between,
    rebalanced_positions,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def make_board():
    board = Board("Roadmap")
    todo = board.create_list("To do")
    doing = board.create_list("Doing")
    done = board.create_list("Done")
    return board, todo, doing, done


def titles(board, list_id):
    return [card.title for card in board.cards(list_id)]


def test_workspace_boards_and_archive():
    kanban = Kanban()
    first = kanban.create_board("Alpha", actor="sara", now=NOW)
    second = kanban.create_board("Beta")
    assert [b.id for b in kanban.boards()] == [first.id, second.id]
    kanban.archive_board(first.id)
    assert [b.id for b in kanban.boards()] == [second.id]
    assert len(kanban.boards(include_archived=True)) == 2
    with pytest.raises(ArchivedError):
        first.create_list("Nope")
    kanban.unarchive_board(first.id)
    assert first.create_list("Back").name == "Back"


def test_lists_get_step_positions_in_order():
    board, _todo, doing, _done = make_board()
    assert [lst.position for lst in board.lists()] == [STEP, 2 * STEP, 3 * STEP]
    assert board.find_list_by_name("doing").id == doing.id
    assert board.find_list_by_name("missing") is None


def test_insert_list_between_and_at_index():
    board, todo, doing, done = make_board()
    review = board.create_list("Review", before_id=done.id)
    assert [lst.name for lst in board.lists()] == ["To do", "Doing", "Review", "Done"]
    assert doing.position < review.position < done.position
    first = board.create_list("Inbox", index=0)
    assert board.lists()[0].id == first.id
    assert first.position < todo.position
    with pytest.raises(InvalidPositionError):
        board.create_list("Bad", before_id=todo.id, index=1)
    with pytest.raises(InvalidPositionError):
        board.create_list("Bad", index=99)


def test_move_list_reorders_with_one_position_change():
    board, todo, doing, done = make_board()
    before = {lst.id: lst.position for lst in board.lists()}
    board.move_list(done.id, index=0)
    assert [lst.name for lst in board.lists()] == ["Done", "To do", "Doing"]
    assert board.get_list(todo.id).position == before[todo.id]
    assert board.get_list(doing.id).position == before[doing.id]


def test_cards_append_in_order():
    board, todo, _, _ = make_board()
    for title in ["A", "B", "C"]:
        board.add_card(todo.id, title)
    assert titles(board, todo.id) == ["A", "B", "C"]
    positions = [card.position for card in board.cards(todo.id)]
    assert positions == [STEP, 2 * STEP, 3 * STEP]


def test_insert_card_between_uses_midpoint():
    board, todo, _, _ = make_board()
    a = board.add_card(todo.id, "A")
    b = board.add_card(todo.id, "B")
    mid = board.add_card(todo.id, "Mid", after_id=a.id)
    assert titles(board, todo.id) == ["A", "Mid", "B"]
    assert mid.position == (a.position + b.position) / 2
    head = board.add_card(todo.id, "Head", before_id=a.id)
    assert head.position == a.position - STEP
    assert titles(board, todo.id)[0] == "Head"


def test_move_card_within_list():
    board, todo, _, _ = make_board()
    cards = [board.add_card(todo.id, t) for t in "ABCD"]
    board.move_card(cards[3].id, todo.id, index=1)
    assert titles(board, todo.id) == ["A", "D", "B", "C"]
    board.move_card(cards[0].id, todo.id)  # to the end
    assert titles(board, todo.id) == ["D", "B", "C", "A"]


def test_move_card_across_lists():
    board, todo, doing, _ = make_board()
    card = board.add_card(todo.id, "Ship it")
    board.add_card(doing.id, "Existing")
    board.move_card(card.id, doing.id, index=0)
    assert titles(board, todo.id) == []
    assert titles(board, doing.id) == ["Ship it", "Existing"]
    assert card.list_id == doing.id


def test_move_card_invalid_position_changes_nothing():
    board, todo, doing, _ = make_board()
    card = board.add_card(todo.id, "A")
    other = board.add_card(doing.id, "B")
    with pytest.raises(InvalidPositionError):
        board.move_card(card.id, todo.id, before_id=other.id)  # not in target list
    with pytest.raises(InvalidPositionError):
        board.move_card(card.id, doing.id, index=5)
    assert card.list_id == todo.id
    assert titles(board, todo.id) == ["A"]


def test_position_between_units():
    assert position_between(None, None) == STEP
    assert position_between(STEP, None) == 2 * STEP
    assert position_between(None, STEP) == 0.0
    assert position_between(0.0, STEP) == STEP / 2
    assert position_between(1.0, 1.0 + 1e-12) is None  # precision exhausted
    with pytest.raises(ValueError):
        position_between(2.0, 1.0)
    assert rebalanced_positions(3) == [STEP, 2 * STEP, 3 * STEP]
    assert rebalanced_positions(0) == []


def test_repeated_inserts_rebalance_and_keep_order():
    board, todo, _, _ = make_board()
    first = board.add_card(todo.id, "first")
    board.add_card(todo.id, "last")
    inserted = []
    for i in range(80):  # far past float midpoint precision between neighbours
        card = board.add_card(todo.id, f"n{i}", after_id=first.id)
        inserted.append(card.title)
    expected = ["first", *reversed(inserted), "last"]
    assert titles(board, todo.id) == expected
    positions = [card.position for card in board.cards(todo.id)]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    # A rebalance happened: gaps are no longer microscopic everywhere.
    assert max(b - a for a, b in itertools.pairwise(positions)) >= STEP / 2


def test_explicit_rebalance_list():
    board, todo, _, _ = make_board()
    for title in "ABC":
        board.add_card(todo.id, title)
    board.add_card(todo.id, "Mid", index=1)
    cards = board.rebalance_list(todo.id)
    assert [card.position for card in cards] == [STEP, 2 * STEP, 3 * STEP, 4 * STEP]
    assert titles(board, todo.id) == ["A", "Mid", "B", "C"]


def test_labels_create_assign_filter():
    board, todo, _, _ = make_board()
    bug = board.create_label("Bug", color="red")
    with pytest.raises(DuplicateLabelError):
        board.create_label("bug")
    card = board.add_card(todo.id, "Crash", label_ids=[bug.id])
    board.add_card(todo.id, "Feature")
    assert [c.title for c in board.cards(label_id=bug.id)] == ["Crash"]
    board.remove_label(card.id, bug.id)
    assert board.cards(label_id=bug.id) == []
    board.add_label(card.id, bug.id)
    assert card.label_ids == {bug.id}
    assert [label.name for label in board.labels()] == ["Bug"]


def test_assignees_assign_unassign_filter():
    board, todo, doing, _ = make_board()
    card = board.add_card(todo.id, "A", assignees=["sara"])
    board.add_card(doing.id, "B", assignees=["omar"])
    board.assign(card.id, "omar")
    board.assign(card.id, "omar")  # idempotent
    assert card.assignees == {"sara", "omar"}
    assert [c.title for c in board.cards(assignee="omar")] == ["A", "B"]
    board.unassign(card.id, "sara")
    assert card.assignees == {"omar"}


def test_due_dates_overdue_with_injected_now():
    board, todo, _, _ = make_board()
    late = board.add_card(todo.id, "Late", due_at=NOW - timedelta(hours=1))
    board.add_card(todo.id, "Future", due_at=NOW + timedelta(days=1))
    board.add_card(todo.id, "No due date")
    assert [c.id for c in board.overdue_cards(NOW)] == [late.id]
    assert late.is_overdue(NOW)
    board.set_due_date(late.id, None)
    assert board.overdue_cards(NOW) == []


def test_due_date_plain_date_is_end_of_day_and_naive_rejected():
    board, todo, _, _ = make_board()
    card = board.add_card(todo.id, "Dated", due_at=date(2026, 12, 21))
    assert not card.is_overdue(datetime(2026, 12, 21, 23, 59, tzinfo=UTC))
    assert card.is_overdue(date(2026, 12, 22))
    with pytest.raises(InvalidKanbanError):
        board.add_card(todo.id, "Naive", due_at=datetime(2026, 12, 21, 9, 0))
    with pytest.raises(InvalidKanbanError):
        board.overdue_cards(datetime(2026, 12, 22, 9, 0))


def test_checklists_and_progress():
    board, todo, _, _ = make_board()
    card = board.add_card(todo.id, "Launch")
    assert card.checklist_progress == 0.0
    checklist = board.add_checklist(card.id, "Steps")
    assert checklist.progress == 0.0
    items = [board.add_checklist_item(card.id, checklist.id, t) for t in ["a", "b", "c", "d"]]
    board.toggle_checklist_item(card.id, checklist.id, items[0].id)
    board.toggle_checklist_item(card.id, checklist.id, items[1].id, done=True)
    assert checklist.progress == 50.0
    assert card.checklist_progress == 50.0
    board.toggle_checklist_item(card.id, checklist.id, items[0].id)  # back off
    assert checklist.progress == 25.0


def test_checklist_errors_and_remove():
    board, todo, _, _ = make_board()
    card = board.add_card(todo.id, "A")
    checklist = board.add_checklist(card.id, "Steps")
    item = board.add_checklist_item(card.id, checklist.id, "only")
    with pytest.raises(InvalidKanbanError):
        board.toggle_checklist_item(card.id, checklist.id, "item-999")
    with pytest.raises(InvalidKanbanError):
        board.add_checklist_item(card.id, "checklist-999", "x")
    board.remove_checklist_item(card.id, checklist.id, item.id)
    assert checklist.items == []


def test_wip_limit_blocks_add_and_changes_nothing():
    board = Board("B")
    doing = board.create_list("Doing", wip_limit=2)
    board.add_card(doing.id, "A")
    board.add_card(doing.id, "B")
    with pytest.raises(WipLimitExceededError):
        board.add_card(doing.id, "C")
    assert titles(board, doing.id) == ["A", "B"]


def test_wip_limit_move_across_but_not_reorder():
    board, todo, doing, _ = make_board()
    board.set_wip_limit(doing.id, 1)
    inside = board.add_card(doing.id, "Inside")
    outside = board.add_card(todo.id, "Outside")
    with pytest.raises(WipLimitExceededError):
        board.move_card(outside.id, doing.id)
    assert outside.list_id == todo.id
    board.move_card(inside.id, doing.id, index=0)  # reorder at limit is fine
    board.set_wip_limit(doing.id, None)
    board.move_card(outside.id, doing.id)
    assert titles(board, doing.id) == ["Inside", "Outside"]


def test_archive_card_hides_and_unarchive_goes_to_end():
    board, todo, _, _ = make_board()
    a = board.add_card(todo.id, "A")
    board.add_card(todo.id, "B")
    board.archive_card(a.id)
    assert titles(board, todo.id) == ["B"]
    assert [c.title for c in board.cards(todo.id, include_archived=True)] == ["A", "B"]
    board.unarchive_card(a.id)
    assert titles(board, todo.id) == ["B", "A"]


def test_unarchive_card_respects_wip_limit():
    board = Board("B")
    doing = board.create_list("Doing", wip_limit=1)
    a = board.add_card(doing.id, "A")
    board.archive_card(a.id)
    board.add_card(doing.id, "B")
    with pytest.raises(WipLimitExceededError):
        board.unarchive_card(a.id)
    assert a.archived


def test_archive_list_hides_cards_until_restored():
    board, todo, doing, _ = make_board()
    board.add_card(todo.id, "A")
    board.archive_list(todo.id)
    assert [lst.id for lst in board.lists()] == [doing.id, board.lists()[1].id]
    assert board.cards() == []
    with pytest.raises(ArchivedError):
        board.add_card(todo.id, "B")
    board.unarchive_list(todo.id)
    assert titles(board, todo.id) == ["A"]


def test_archived_card_cannot_move():
    board, todo, doing, _ = make_board()
    card = board.add_card(todo.id, "A")
    board.archive_card(card.id)
    with pytest.raises(ArchivedError):
        board.move_card(card.id, doing.id)


def test_activity_log_per_board_and_card():
    board, todo, doing, _ = make_board()
    card = board.add_card(todo.id, "A", actor="sara", now=NOW)
    board.move_card(card.id, doing.id, actor="omar", now=NOW)
    board.archive_card(card.id)
    kinds = [entry.kind for entry in board.activity()]
    assert kinds[0] == "board_created"
    assert kinds.count("list_created") == 3
    card_entries = board.activity(card_id=card.id)
    assert [e.kind for e in card_entries] == ["card_created", "card_moved", "card_archived"]
    assert card_entries[0].actor == "sara"
    assert card_entries[0].at == NOW
    assert [e.seq for e in board.activity()] == list(range(1, len(kinds) + 1))
    assert len(board.activity(kind="card_moved")) == 1
    assert board.activity(list_id=doing.id)[-1].kind == "card_archived"


def test_board_stats():
    board, todo, doing, _ = make_board()
    bug = board.create_label("Bug")
    a = board.add_card(
        todo.id, "A", assignees=["sara"], label_ids=[bug.id], due_at=NOW - timedelta(days=1)
    )
    board.add_card(doing.id, "B", assignees=["sara", "omar"])
    gone = board.add_card(doing.id, "C")
    board.archive_card(gone.id)
    checklist = board.add_checklist(a.id, "Steps")
    item = board.add_checklist_item(a.id, checklist.id, "x")
    board.toggle_checklist_item(a.id, checklist.id, item.id)
    stats = board.stats(now=NOW)
    assert stats.total_lists == 3 and stats.active_lists == 3
    assert stats.total_cards == 3 and stats.active_cards == 2 and stats.archived_cards == 1
    assert stats.cards_per_list[todo.id] == 1
    assert stats.overdue_cards == 1
    assert board.stats().overdue_cards is None
    assert stats.checklist_items == 1 and stats.checklist_done == 1
    assert stats.assignee_counts == {"sara": 2, "omar": 1}
    assert stats.label_counts == {bug.id: 1}


def test_update_card_fields():
    board, todo, _, _ = make_board()
    card = board.add_card(todo.id, "Old", description="d", now=NOW)
    board.update_card(card.id, title="New", due_at=date(2027, 1, 1), now=NOW)
    assert card.title == "New" and card.description == "d"
    assert card.due_at == date(2027, 1, 1)
    with pytest.raises(InvalidKanbanError):
        board.update_card(card.id, title="  ")


def test_validation_and_unknown_ids():
    board, todo, _, _ = make_board()
    with pytest.raises(InvalidKanbanError):
        Board(" ")
    with pytest.raises(InvalidKanbanError):
        board.create_list("")
    with pytest.raises(InvalidKanbanError):
        board.create_list("X", wip_limit=0)
    with pytest.raises(UnknownListError):
        board.add_card("list-999", "A")
    with pytest.raises(UnknownCardError):
        board.get_card("card-999")
    with pytest.raises(InvalidKanbanError):
        board.add_card(todo.id, "A", assignees=[""])


def test_unicode_names_preserved():
    board = Board("نقشه راه 🚀")
    lst = board.create_list("در حال انجام")
    card = board.add_card(lst.id, "پښتو کیبورډ — café")
    assert board.name == "نقشه راه 🚀"
    assert card.title == "پښتو کیبورډ — café"
    assert board.find_list_by_name("در حال انجام").id == lst.id
