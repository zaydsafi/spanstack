"""Tests for spanstack-forum."""

from datetime import UTC, datetime, timedelta

import pytest

from spanstack_forum import (
    DeletedError,
    Forum,
    NotificationKind,
    PermissionDeniedError,
    ReputationConfig,
    Role,
    ThreadLockedError,
    ValidationError,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def forum():
    f = Forum(clock=lambda: NOW)
    category = f.add_category("General")
    board = f.add_board(category.id, "Announcements")
    f.board = board
    f.category = category
    return f


def make_thread(forum, author="ada", title="Welcome", body="Hello all"):
    return forum.create_thread(forum.board.id, author, title, body)


def test_structure_requires_admin(forum):
    with pytest.raises(PermissionDeniedError):
        forum.add_category("Nope", role=Role.MEMBER)
    with pytest.raises(PermissionDeniedError):
        forum.add_board(forum.category.id, "Nope", role="moderator")
    board = forum.add_board(forum.category.id, "Help", role="admin")
    assert [b.name for b in forum.boards_in(forum.category.id)] == ["Announcements", "Help"]
    assert board.category_id == forum.category.id
    with pytest.raises(ValidationError):
        forum.add_category("  ")


def test_create_thread_and_reply(forum):
    thread = make_thread(forum)
    reply = forum.reply(thread.id, "ben", "Hi Ada")
    posts = forum.posts_in(thread.id)
    assert [p.body for p in posts] == ["Hello all", "Hi Ada"]
    assert reply.thread_id == thread.id
    assert forum.user_post_count("ada") == 1
    with pytest.raises(ValidationError):
        forum.create_thread(forum.board.id, "ada", "", "body")
    with pytest.raises(ValidationError):
        forum.reply(thread.id, "ben", "  ")


def test_threads_pinned_first_then_recent(forum):
    old = make_thread(forum, title="Old")
    make_thread(forum, title="Newer")
    forum.pin_thread(old.id, role=Role.MODERATOR)
    assert [t.title for t in forum.threads_in(forum.board.id)] == ["Old", "Newer"]
    forum.pin_thread(old.id, pinned=False, role=Role.ADMIN)
    assert forum.threads_in(forum.board.id)[0].title == "Newer"


def test_pin_lock_move_require_moderator(forum):
    thread = make_thread(forum)
    for action in (
        lambda: forum.pin_thread(thread.id, role=Role.MEMBER),
        lambda: forum.lock_thread(thread.id, role=Role.MEMBER),
        lambda: forum.move_thread(thread.id, forum.board.id, role=Role.MEMBER),
        lambda: forum.delete_thread(thread.id, role=Role.MEMBER),
    ):
        with pytest.raises(PermissionDeniedError):
            action()


def test_locked_thread_rejects_posts(forum):
    thread = make_thread(forum)
    forum.lock_thread(thread.id, role=Role.MODERATOR)
    with pytest.raises(ThreadLockedError):
        forum.reply(thread.id, "ben", "anyone there?")
    with pytest.raises(ThreadLockedError):
        forum.reply(thread.id, "mod", "mod post", role=Role.MODERATOR)
    forum.lock_thread(thread.id, locked=False, role=Role.MODERATOR)
    assert forum.reply(thread.id, "ben", "back open").body == "back open"


def test_move_thread(forum):
    other = forum.add_board(forum.category.id, "Off-topic")
    thread = make_thread(forum)
    forum.move_thread(thread.id, other.id, role=Role.MODERATOR)
    assert forum.threads_in(forum.board.id) == []
    assert [t.id for t in forum.threads_in(other.id)] == [thread.id]


def test_soft_delete_thread(forum):
    thread = make_thread(forum)
    forum.delete_thread(thread.id, role=Role.MODERATOR)
    assert forum.threads_in(forum.board.id) == []
    assert forum.search("welcome") == []
    with pytest.raises(DeletedError):
        forum.get_thread(thread.id)
    with pytest.raises(DeletedError):
        forum.reply(thread.id, "ben", "hello?")
    assert forum.get_thread(thread.id, include_deleted=True).deleted is True


def test_delete_post_permissions(forum):
    thread = make_thread(forum)
    reply = forum.reply(thread.id, "ben", "mine")
    with pytest.raises(PermissionDeniedError):
        forum.delete_post(reply.id, user="cy", role=Role.MEMBER)
    forum.delete_post(reply.id, user="ben")  # author may delete own
    assert [p.body for p in forum.posts_in(thread.id)] == ["Hello all"]
    with pytest.raises(DeletedError):
        forum.delete_post(reply.id, user="ben")
    first = forum.posts_in(thread.id)[0]
    forum.delete_post(first.id, user="mod", role=Role.MODERATOR)
    assert forum.posts_in(thread.id) == []


def test_edit_post_permissions(forum):
    thread = make_thread(forum)
    post = forum.posts_in(thread.id)[0]
    with pytest.raises(PermissionDeniedError):
        forum.edit_post(post.id, "hacked", user="ben")
    edited = forum.edit_post(post.id, "Hello everyone", user="ada")
    assert edited.body == "Hello everyone" and edited.edited_at == NOW
    forum.edit_post(post.id, "Moderated", user="mod", role=Role.MODERATOR)
    assert forum.get_post(post.id).body == "Moderated"


def test_reputation_points_and_levels(forum):
    thread = make_thread(forum)  # ada +10
    reply = forum.reply(thread.id, "ben", "answer")  # ben +5
    forum.like_post(reply.id, user="ada")  # ben +2
    forum.accept_answer(thread.id, reply.id, user="ada")  # ben +15
    assert forum.reputation("ada") == 10
    assert forum.reputation("ben") == 22
    assert forum.level("ben") == "newcomer"
    assert forum.leaderboard()[0] == ("ben", 22, "newcomer")


def test_like_rules_no_self_no_double_unlike(forum):
    thread = make_thread(forum)
    post = forum.posts_in(thread.id)[0]
    with pytest.raises(ValidationError):
        forum.like_post(post.id, user="ada")
    forum.like_post(post.id, user="ben")
    forum.like_post(post.id, user="ben")  # idempotent
    assert forum.reputation("ada") == 12
    forum.unlike_post(post.id, user="ben")
    forum.unlike_post(post.id, user="ben")  # idempotent
    assert forum.reputation("ada") == 10
    assert post.likes == set()


def test_accept_answer_moves_points_and_permissions(forum):
    thread = make_thread(forum)
    first = forum.reply(thread.id, "ben", "first answer")
    second = forum.reply(thread.id, "cy", "better answer")
    with pytest.raises(PermissionDeniedError):
        forum.accept_answer(thread.id, first.id, user="ben")
    forum.accept_answer(thread.id, first.id, user="ada")
    assert forum.reputation("ben") == 5 + 15
    forum.accept_answer(thread.id, second.id, user="mod", role=Role.MODERATOR)
    assert forum.reputation("ben") == 5  # points moved away
    assert forum.reputation("cy") == 5 + 15
    assert thread.accepted_post_id == second.id
    forum.accept_answer(thread.id, second.id, user="ada")  # no double award
    assert forum.reputation("cy") == 20


def test_accept_answer_wrong_thread(forum):
    thread = make_thread(forum)
    other = make_thread(forum, title="Other")
    foreign = forum.posts_in(other.id)[0]
    with pytest.raises(ValidationError):
        forum.accept_answer(thread.id, foreign.id, user="ada")


def test_custom_reputation_config_and_levels():
    config = ReputationConfig(
        thread_points=1,
        post_points=1,
        like_received_points=1,
        accepted_answer_points=100,
        levels=((0, "rookie"), (100, "pro")),
    )
    f = Forum(clock=lambda: NOW, reputation=config)
    cat = f.add_category("C")
    board = f.add_board(cat.id, "B")
    thread = f.create_thread(board.id, "ada", "Q", "question")
    answer = f.reply(thread.id, "ben", "answer")
    f.accept_answer(thread.id, answer.id, user="ada")
    assert f.reputation("ben") == 101
    assert f.level("ben") == "pro"
    assert f.level("nobody") == "rookie"


def test_watch_thread_notifications(forum):
    thread = make_thread(forum)
    forum.watch_thread(thread.id, user="ben")
    forum.watch_thread(thread.id, user="cy")
    forum.reply(thread.id, "cy", "news")  # cy does not notify self
    ben_notes = forum.notifications_for("ben", unread_only=True)
    assert len(ben_notes) == 1
    assert ben_notes[0].kind is NotificationKind.NEW_POST
    assert ben_notes[0].actor == "cy"
    assert forum.notifications_for("cy") == []
    assert forum.watchers_of(thread.id) == {"ben", "cy"}


def test_watch_board_notifications_and_unwatch(forum):
    forum.watch_board(forum.board.id, user="ben")
    make_thread(forum)  # new thread notifies board watcher
    notes = forum.notifications_for("ben")
    assert len(notes) == 1 and notes[0].kind is NotificationKind.NEW_THREAD
    forum.unwatch_board(forum.board.id, user="ben")
    make_thread(forum, title="Second")
    assert len(forum.notifications_for("ben")) == 1


def test_unwatch_thread_stops_notifications(forum):
    thread = make_thread(forum)
    forum.watch_thread(thread.id, user="ben")
    forum.unwatch_thread(thread.id, user="ben")
    forum.reply(thread.id, "cy", "news")
    assert forum.notifications_for("ben") == []


def test_notification_read_flow(forum):
    thread = make_thread(forum)
    forum.watch_thread(thread.id, user="ben")
    forum.reply(thread.id, "cy", "one")
    forum.reply(thread.id, "cy", "two")
    notes = forum.notifications_for("ben", unread_only=True)
    assert len(notes) == 2
    with pytest.raises(PermissionDeniedError):
        forum.mark_notification_read(notes[0].id, user="cy")
    forum.mark_notification_read(notes[0].id, user="ben")
    assert len(forum.notifications_for("ben", unread_only=True)) == 1
    assert forum.mark_all_read("ben") == 1
    assert forum.notifications_for("ben", unread_only=True) == []


def test_accepted_answer_notification(forum):
    thread = make_thread(forum)
    answer = forum.reply(thread.id, "ben", "answer")
    forum.accept_answer(thread.id, answer.id, user="ada")
    notes = forum.notifications_for("ben")
    assert [n.kind for n in notes] == [NotificationKind.ACCEPTED_ANSWER]


def test_search(forum):
    thread = make_thread(forum, title="Release notes", body="Version two is out")
    forum.reply(thread.id, "ben", "Great release!")
    make_thread(forum, title="Unrelated", body="nothing here")
    hits = forum.search("RELEASE")
    assert len(hits) == 2
    assert hits[0]["title"] == "Release notes"
    assert forum.search("") == []
    assert forum.search("absent") == []
    assert len(forum.search("release", board_id=forum.board.id)) == 2
    other = forum.add_board(forum.category.id, "Other")
    assert forum.search("release", board_id=other.id) == []


def test_search_hooks_fire_on_index_events(forum):
    events = []
    hook = events.append
    forum.register_search_hook(hook)
    forum.register_search_hook(hook)  # duplicate registration ignored
    thread = make_thread(forum)
    reply = forum.reply(thread.id, "ben", "hi")
    forum.edit_post(reply.id, "hi there", user="ben")
    forum.delete_post(reply.id, user="ben")
    forum.delete_thread(thread.id, role=Role.MODERATOR)
    assert [e.kind for e in events] == [
        "thread_created",
        "post_created",
        "post_edited",
        "post_deleted",
        "thread_deleted",
    ]
    assert events[0].title == "Welcome"
    forum.unregister_search_hook(hook)
    make_thread(forum, title="Silent")
    assert len(events) == 5


def test_board_stats_and_views(forum):
    thread = make_thread(forum)
    forum.reply(thread.id, "ben", "hi")
    forum.pin_thread(thread.id, role=Role.MODERATOR)
    forum.view_thread(thread.id)
    forum.view_thread(thread.id)
    assert thread.views == 2
    assert forum.board_stats(forum.board.id) == {
        "threads": 1,
        "posts": 2,
        "pinned": 1,
        "locked": 0,
    }


def test_role_parsing_and_naive_datetime_rejected(forum):
    assert Role.parse("moderator") is Role.MODERATOR
    with pytest.raises(ValidationError):
        Role.parse("superuser")
    with pytest.raises(ValidationError):
        forum.create_thread(
            forum.board.id,
            "ada",
            "T",
            "B",
            now=datetime(2026, 1, 1),  # naive
        )
    later = NOW + timedelta(hours=1)
    thread = forum.create_thread(forum.board.id, "ada", "T", "B", now=later)
    assert thread.created_at == later


def test_unknown_entities(forum):
    from spanstack_forum import NotFoundError

    with pytest.raises(NotFoundError):
        forum.get_board("board-999")
    with pytest.raises(NotFoundError):
        forum.reply("thread-999", "ada", "hi")
    with pytest.raises(NotFoundError):
        forum.like_post("post-999", user="ada")
    with pytest.raises(NotFoundError):
        forum.mark_notification_read("notification-999", user="ada")


def test_version():
    import spanstack_forum

    assert spanstack_forum.__version__ == "0.24.0-alpha"
