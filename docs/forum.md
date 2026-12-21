# Forum (`spanstack-forum`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Forum domain core for Spanstack: categories/boards, threads/posts,
moderation (pin/lock/move/soft-delete), reputation with levels,
watch/subscribe notifications, in-memory search with registerable hooks,
and role-based permissions (`member` / `moderator` / `admin`).
Stdlib only; no network, no persistence.

Global-first: no locale or timezone defaults; datetimes must be
timezone-aware. Identity/auth belong to the host — callers pass a user
id and a `Role` on every mutating call.

```python
from spanstack_forum import Forum, Role

forum = Forum()
category = forum.add_category("General")  # admin only
board = forum.add_board(category.id, "Announcements")  # admin only

thread = forum.create_thread(board.id, "ada", "Welcome", "Hello all")
forum.watch_thread(thread.id, user="ben")
reply = forum.reply(thread.id, "cy", "Hi Ada")  # notifies ben
forum.like_post(reply.id, user="ada")  # +2 reputation
forum.accept_answer(thread.id, reply.id, user="ada")  # +15 reputation
forum.reputation("cy"), forum.level("cy")
forum.notifications_for("ben", unread_only=True)

forum.pin_thread(thread.id, role=Role.MODERATOR)
forum.lock_thread(thread.id, role=Role.MODERATOR)  # replies now raise
forum.search("welcome")
forum.register_search_hook(lambda event: print(event.kind, event.thread_id))
```

## Pieces

- Structure: admins create categories/boards; anyone may start threads
  and reply. Thread lists are pinned-first, then most recently updated.
- Moderation (moderator+): pin/unpin, lock/unlock, move between boards,
  soft-delete threads. Authors may edit/delete their own posts;
  moderators may edit/delete anyone's. Soft-deleted content stays stored
  but is hidden from lists, search and replies. A locked thread rejects
  all new posts until unlocked.
- Reputation (`ReputationConfig`, fully replaceable): points for starting
  a thread, posting, receiving a like and having an answer accepted;
  changing the accepted answer moves the points; unliking removes them.
  Self-likes and double-likes never award points. `level()` and
  `leaderboard()` derive from configurable thresholds.
- Watch: `watch_thread` / `watch_board` subscribers get a `Notification`
  on new posts/threads (never for their own), plus accepted-answer
  notifications; `notifications_for`, `mark_notification_read`,
  `mark_all_read` manage the inbox.
- Search: naive case-insensitive substring search over live titles and
  bodies, optionally per board. `register_search_hook` callbacks fire on
  thread/post create, edit and delete events (`SearchEvent`) so a host
  can feed an external index; a raising hook propagates to the caller.

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no auth/sessions, no spam/abuse tooling, no uploads, no
  rich text/markdown rendering, no email/push delivery. The host owns
  persistence, identity, authorization and notification delivery.
- Search has no ranking, stemming or language awareness — use the hooks
  to plug in a real index. Reputation is points only; it grants no
  permissions by itself (roles stay host-assigned).
- No private messages, polls, attachments, or per-board ACLs.
- IDs are process-local sequences (`thread-1`, ...); hosts that persist
  must map or replace them.
