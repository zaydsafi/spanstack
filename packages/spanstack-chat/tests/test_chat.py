import pytest
from spanstack_chat import (
    ChatError,
    ChatPermissionError,
    ChatService,
    ConversationKind,
    MemberRole,
    NotMemberError,
    UnknownConversationError,
    UnknownMessageError,
    channel_for,
    make_realtime_hook,
)


@pytest.fixture
def clock():
    state = {"now": 1000.0}
    return state


@pytest.fixture
def chat(clock):
    return ChatService(clock=lambda: clock["now"], typing_ttl=5.0)


# -- conversations ---------------------------------------------------------
def test_create_dm_idempotent(chat):
    dm = chat.create_dm("ada", "bob")
    assert dm.kind is ConversationKind.DM
    assert dm.members == ("ada", "bob")
    assert chat.create_dm("bob", "ada").id == dm.id
    with pytest.raises(ChatError):
        chat.create_dm("ada", "ada")


def test_create_group_owner_and_members(chat):
    group = chat.create_group("ada", ["bob", "cy", "bob"], title="team")
    assert group.kind is ConversationKind.GROUP
    assert group.title == "team"
    assert group.members == ("ada", "bob", "cy")
    assert group.role_of("ada") is MemberRole.OWNER
    assert group.role_of("bob") is MemberRole.MEMBER
    assert chat.role_of("cy", group.id) is MemberRole.MEMBER


def test_list_conversations_recent_first(chat, clock):
    dm = chat.create_dm("ada", "bob")
    clock["now"] += 10
    group = chat.create_group("ada", ["cy"])
    assert [c.id for c in chat.list_conversations("ada")] == [group.id, dm.id]
    clock["now"] += 10
    chat.send_message("bob", dm.id, "ping")
    assert [c.id for c in chat.list_conversations("ada")] == [dm.id, group.id]
    assert chat.list_conversations("nobody") == []


def test_unknown_conversation_and_message(chat):
    with pytest.raises(UnknownConversationError):
        chat.get_conversation("chat-99")
    with pytest.raises(UnknownMessageError):
        chat.get_message("ada", "msg-99")


def test_channel_naming(chat):
    dm = chat.create_dm("ada", "bob")
    assert channel_for(dm.id) == f"private-chat.{dm.id}"
    assert dm.channel == f"private-chat.{dm.id}"


# -- membership ---------------------------------------------------------------
def test_add_member_owner_only(chat):
    group = chat.create_group("ada", ["bob"])
    with pytest.raises(ChatPermissionError):
        chat.add_member("bob", group.id, "cy")
    updated = chat.add_member("ada", group.id, "cy")
    assert "cy" in updated.members
    # Re-adding is a no-op.
    assert chat.add_member("ada", group.id, "cy").members.count("cy") == 1


def test_add_member_to_dm_rejected(chat):
    dm = chat.create_dm("ada", "bob")
    with pytest.raises(ChatError):
        chat.add_member("ada", dm.id, "cy")


def test_remove_member_and_leave(chat):
    group = chat.create_group("ada", ["bob", "cy"])
    with pytest.raises(ChatPermissionError):
        chat.remove_member("bob", group.id, "cy")
    chat.remove_member("ada", group.id, "cy")
    assert not chat.is_member("cy", group.id)
    chat.leave("bob", group.id)
    assert chat.members("ada", group.id) == ["ada"]


def test_owner_leaving_transfers_ownership(chat):
    group = chat.create_group("ada", ["bob", "cy"])
    chat.leave("ada", group.id)
    assert chat.role_of("bob", group.id) is MemberRole.OWNER


def test_last_member_leaving_deletes_conversation(chat):
    group = chat.create_group("ada")
    msg = chat.send_message("ada", group.id, "alone")
    chat.leave("ada", group.id)
    with pytest.raises(UnknownConversationError):
        chat.get_conversation(group.id)
    with pytest.raises(UnknownMessageError):
        chat.get_message("ada", msg.id)


def test_set_role_and_last_owner_protection(chat):
    group = chat.create_group("ada", ["bob"])
    with pytest.raises(ChatError):
        chat.set_role("ada", group.id, "ada", MemberRole.MEMBER)
    chat.set_role("ada", group.id, "bob", "owner")
    assert chat.role_of("bob", group.id) is MemberRole.OWNER
    chat.set_role("bob", group.id, "ada", "member")
    assert chat.role_of("ada", group.id) is MemberRole.MEMBER
    with pytest.raises(ChatError):
        chat.set_role("bob", group.id, "ada", "superuser")


# -- permission checks ------------------------------------------------------------
def test_non_member_cannot_read_or_post(chat):
    group = chat.create_group("ada", ["bob"])
    msg = chat.send_message("ada", group.id, "secret")
    for call in (
        lambda: chat.send_message("eve", group.id, "hi"),
        lambda: chat.list_messages("eve", group.id),
        lambda: chat.get_message("eve", msg.id),
        lambda: chat.get_conversation(group.id, user_id="eve"),
        lambda: chat.members("eve", group.id),
        lambda: chat.mark_read("eve", group.id),
        lambda: chat.unread_count("eve", group.id),
        lambda: chat.set_typing("eve", group.id),
        lambda: chat.react("eve", msg.id, "👍"),
        lambda: chat.search_messages("eve", "secret", conversation_id=group.id),
    ):
        with pytest.raises(NotMemberError):
            call()


def test_removed_member_loses_access(chat):
    group = chat.create_group("ada", ["bob"])
    chat.send_message("ada", group.id, "hi")
    chat.remove_member("ada", group.id, "bob")
    with pytest.raises(NotMemberError):
        chat.list_messages("bob", group.id)


# -- messages ---------------------------------------------------------------------
def test_send_and_list_messages(chat, clock):
    dm = chat.create_dm("ada", "bob")
    chat.send_message("ada", dm.id, "one")
    clock["now"] += 1
    chat.send_message("bob", dm.id, "two")
    msgs = chat.list_messages("ada", dm.id)
    assert [m.body for m in msgs] == ["one", "two"]
    assert msgs[0].sender_id == "ada"
    assert not msgs[0].edited and not msgs[0].deleted


def test_send_validates_body(chat):
    dm = chat.create_dm("ada", "bob")
    for bad in ("", "   ", None, "x" * 10_001):
        with pytest.raises(ChatError):
            chat.send_message("ada", dm.id, bad)


def test_list_messages_pagination(chat):
    dm = chat.create_dm("ada", "bob")
    for i in range(5):
        chat.send_message("ada", dm.id, f"m{i}")
    page = chat.list_messages("bob", dm.id, limit=2)
    assert [m.body for m in page] == ["m3", "m4"]
    older = chat.list_messages("bob", dm.id, limit=2, before_id=page[0].id)
    assert [m.body for m in older] == ["m1", "m2"]


def test_edit_message_history(chat, clock):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "teh cat")
    clock["now"] += 5
    edited = chat.edit_message("ada", msg.id, "the cat")
    assert edited.edited is True
    assert edited.body == "the cat"
    assert [h.body for h in edited.edit_history] == ["teh cat"]
    edited = chat.edit_message("ada", msg.id, "the dog")
    assert [h.body for h in edited.edit_history] == ["teh cat", "the cat"]
    with pytest.raises(ChatPermissionError):
        chat.edit_message("bob", msg.id, "hijack")


def test_soft_delete_hides_body_and_history(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "oops")
    chat.edit_message("ada", msg.id, "oops v2")
    with pytest.raises(ChatPermissionError):
        chat.delete_message("bob", msg.id)  # DM peer is not an owner
    deleted = chat.delete_message("ada", msg.id)
    assert deleted.deleted is True
    assert deleted.body == ""
    assert deleted.edit_history == ()
    assert chat.list_messages("bob", dm.id)[0].deleted is True
    with pytest.raises(ChatError):
        chat.edit_message("ada", msg.id, "revive")


def test_owner_can_delete_others_message(chat):
    group = chat.create_group("ada", ["bob"])
    msg = chat.send_message("bob", group.id, "spam")
    assert chat.delete_message("ada", msg.id).deleted is True


# -- read receipts -------------------------------------------------------------------
def test_unread_counts_and_mark_read(chat):
    dm = chat.create_dm("ada", "bob")
    chat.send_message("ada", dm.id, "one")
    chat.send_message("ada", dm.id, "two")
    assert chat.unread_count("bob", dm.id) == 2
    assert chat.unread_count("ada", dm.id) == 0  # own messages never unread
    assert chat.mark_read("bob", dm.id) == 0
    chat.send_message("ada", dm.id, "three")
    assert chat.total_unread("bob") == 1


def test_mark_read_partial_and_never_backwards(chat):
    dm = chat.create_dm("ada", "bob")
    first = chat.send_message("ada", dm.id, "one")
    chat.send_message("ada", dm.id, "two")
    assert chat.mark_read("bob", dm.id, first.id) == 1
    assert chat.mark_read("bob", dm.id, first.id) == 1
    chat.mark_read("bob", dm.id)
    assert chat.mark_read("bob", dm.id, first.id) == 0  # no going back


def test_read_receipts_and_read_by(chat):
    group = chat.create_group("ada", ["bob", "cy"])
    msg = chat.send_message("ada", group.id, "hi all")
    assert chat.read_receipts("ada", group.id)["bob"] is None
    assert chat.message_read_by("ada", msg.id) == []
    chat.mark_read("bob", group.id)
    assert chat.read_receipts("ada", group.id)["bob"] == msg.id
    assert chat.message_read_by("ada", msg.id) == ["bob"]


def test_new_member_starts_caught_up(chat):
    group = chat.create_group("ada", ["bob"])
    chat.send_message("ada", group.id, "before cy")
    chat.add_member("ada", group.id, "cy")
    assert chat.unread_count("cy", group.id) == 0
    assert len(chat.list_messages("cy", group.id)) == 1  # history readable


def test_deleted_message_not_unread(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "gone soon")
    assert chat.unread_count("bob", dm.id) == 1
    chat.delete_message("ada", msg.id)
    assert chat.unread_count("bob", dm.id) == 0


# -- typing ----------------------------------------------------------------------------
def test_typing_indicator_ttl(chat, clock):
    dm = chat.create_dm("ada", "bob")
    chat.set_typing("ada", dm.id)
    assert chat.typing_users("bob", dm.id) == ["ada"]
    assert chat.typing_users("ada", dm.id) == []  # never includes self
    clock["now"] += 4
    chat.set_typing("ada", dm.id)  # refresh extends the TTL
    clock["now"] += 4
    assert chat.typing_users("bob", dm.id) == ["ada"]
    clock["now"] += 2  # past the refreshed expiry
    assert chat.typing_users("bob", dm.id) == []


def test_typing_stop_and_send_clears(chat):
    dm = chat.create_dm("ada", "bob")
    chat.set_typing("ada", dm.id)
    chat.stop_typing("ada", dm.id)
    assert chat.typing_users("bob", dm.id) == []
    chat.set_typing("ada", dm.id)
    chat.send_message("ada", dm.id, "done typing")
    assert chat.typing_users("bob", dm.id) == []


# -- reactions ----------------------------------------------------------------------------
def test_message_reactions_toggle_and_counts(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "hi")
    assert chat.react("bob", msg.id, "👍") is not None
    chat.react("bob", msg.id, "❤️")  # distinct reactions coexist
    chat.react("ada", msg.id, "👍")
    assert chat.reaction_counts("ada", msg.id) == {"👍": 2, "❤️": 1}
    assert sorted(chat.user_reactions("bob", msg.id)) == ["❤️", "👍"]
    assert chat.react("bob", msg.id, "👍") is None  # toggle off
    assert chat.reaction_counts("ada", msg.id) == {"👍": 1, "❤️": 1}


def test_react_to_deleted_rejected_and_cleared(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "hi")
    chat.react("bob", msg.id, "👍")
    chat.delete_message("ada", msg.id)
    assert chat.reactions("bob", msg.id) == []
    with pytest.raises(ChatError):
        chat.react("bob", msg.id, "👍")


# -- search ---------------------------------------------------------------------------------
def test_search_member_only_and_case_insensitive(chat):
    dm = chat.create_dm("ada", "bob")
    group = chat.create_group("ada", ["cy"])
    chat.send_message("ada", dm.id, "The Quarterly Report")
    chat.send_message("cy", group.id, "report from cy")
    chat.send_message("bob", dm.id, "unrelated")
    hits = chat.search_messages("ada", "REPORT")
    assert [m.body for m in hits] == ["report from cy", "The Quarterly Report"]
    assert [m.body for m in chat.search_messages("bob", "report")] == ["The Quarterly Report"]
    assert chat.search_messages("eve", "report") == []
    assert chat.search_messages("ada", "  ") == []


def test_search_scoped_and_excludes_deleted(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "needle")
    chat.send_message("bob", dm.id, "another needle")
    assert len(chat.search_messages("ada", "needle", conversation_id=dm.id)) == 2
    chat.delete_message("ada", msg.id)
    assert len(chat.search_messages("ada", "needle", conversation_id=dm.id)) == 1


# -- realtime hooks ----------------------------------------------------------------------------
def test_events_recorded_by_default(chat):
    dm = chat.create_dm("ada", "bob")
    msg = chat.send_message("ada", dm.id, "hi")
    chat.set_typing("bob", dm.id)
    chat.react("bob", msg.id, "👍")
    chat.mark_read("bob", dm.id)
    events = [(e.channel, e.event) for e in chat.events]
    assert events == [
        (dm.channel, "conversation.created"),
        (dm.channel, "message.created"),
        (dm.channel, "typing.started"),
        (dm.channel, "reaction.added"),
        (dm.channel, "read.updated"),
    ]
    created = chat.events[1]
    assert created.data["message_id"] == msg.id
    assert created.data["conversation_id"] == dm.id


def test_on_event_callback_and_realtime_hook():
    received = []
    chat = ChatService(on_event=lambda ch, ev, data: received.append((ch, ev, data)))
    dm = chat.create_dm("ada", "bob")
    chat.send_message("ada", dm.id, "hi")
    assert [ev for _, ev, _ in received] == ["conversation.created", "message.created"]
    assert chat.events == []  # callback replaces recording

    class FakeBroker:
        def __init__(self):
            self.calls = []

        def broadcast(self, event, data, channel=None):
            self.calls.append((channel, event, data))
            return 1

    broker = FakeBroker()
    wired = ChatService(on_event=make_realtime_hook(broker))
    group = wired.create_group("ada", ["bob"])
    wired.send_message("bob", group.id, "yo")
    assert broker.calls[-1][0] == f"private-chat.{group.id}"
    assert broker.calls[-1][1] == "message.created"
    assert broker.calls[-1][2]["body"] == "yo"
