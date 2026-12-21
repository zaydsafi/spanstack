# Chat (`spanstack-chat`)

Status: **TESTED incl. realtime hook vs real broker (in-memory; no E2E)** (0.18.0-alpha). Package README is the source; mirrored here.

Chat primitives for Spanstack: DM and group conversations, messages,
read receipts, typing indicators, reactions and search. Stdlib-only,
in-memory; user ids are opaque hashables owned by the host app.

```python
from spanstack_chat import ChatService, make_realtime_hook

chat = ChatService(on_event=make_realtime_hook(broker))  # realtime optional
dm = chat.create_dm("ada", "bob")  # idempotent per pair
group = chat.create_group("ada", ["bob"], title="team")  # ada = owner
msg = chat.send_message("ada", dm.id, "hello")
chat.edit_message("ada", msg.id, "hello!")  # edit_history keeps prior body
chat.mark_read("bob", dm.id)
chat.unread_count("bob", dm.id)  # 0
chat.set_typing("bob", dm.id)  # TTL, default 5s
chat.react("bob", msg.id, "👍")  # toggle per reaction
chat.search_messages("ada", "hello")  # member-only, substring
```

- Conversations: `create_dm` (fixed pair), `create_group` (creator is
  owner; `add_member/remove_member/leave/set_role`, owner-only except
  leaving). If the last owner leaves, ownership passes to the
  longest-standing member; an emptied conversation is deleted.
  Non-members cannot read, post, react, search or see receipts —
  every conversation-scoped call raises `NotMemberError`.
- Messages: send, edit (sender only, `edited` flag + `edit_history`),
  soft delete (sender or group owner; body/history hidden, record
  kept), `list_messages` with `before_id` paging.
- Read receipts: per-member last-read marker (`mark_read`,
  `read_receipts`, `message_read_by`), `unread_count`/`total_unread`;
  own and deleted messages never count as unread, and new group
  members start caught up.
- Typing: `set_typing/stop_typing/typing_users` with TTL expiry
  against an injectable clock; sending clears your indicator.
- Realtime hooks: `on_event(channel, event, data)` fires after each
  mutation (`message.created/edited/deleted`, `typing.started/stopped`,
  `reaction.added/removed`, `member.added/removed`,
  `conversation.created`, `read.updated`) on channel
  `private-chat.{conversation_id}` — spanstack-realtime naming, so
  `make_realtime_hook(broker)` wires a broker duck-typed with no hard
  dependency. Without a callback, events accumulate in `chat.events`.
  Authorize the private channel for conversation members in the
  broker's authorize callback.

Limits: single-process in-memory state — no persistence, delivery
guarantees, offline queue, attachments, threads/replies, E2E
encryption, or moderation beyond owner delete. Search is a substring
scan over member conversations, not an index. Callback exceptions
propagate after the mutation is applied.
