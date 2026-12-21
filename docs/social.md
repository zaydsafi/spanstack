# Social (`spanstack-social`)

Status: **TESTED (in-memory; feed fan-out-on-read scan)** (0.18.0-alpha). Package README is the source; mirrored here.

Social graph primitives for Spanstack: follows, typed reactions,
bookmarks, mentions, an activity feed, blocks/mutes and private
accounts. Stdlib-only, in-memory; user/post ids are opaque hashables
owned by the host app (users auto-register as public on first use).

```python
from spanstack_social import SocialGraph

social = SocialGraph(username_resolver=lambda name: db.lookup_user_id(name))
social.register_user("ada", username="ada", private=True)
social.follow("bob", "ada")  # FollowStatus.PENDING
social.approve_follow_request("ada", "bob")  # or deny_follow_request
post = social.create_post("ada", "hello @bob")
social.react("bob", post.id, "love")  # toggle; new type replaces
social.bookmark("bob", post.id)
page = social.feed("bob", limit=20)  # FeedPage(items, next_cursor)
page2 = social.feed("bob", limit=20, cursor=page.next_cursor)
social.mentioned_user_ids("hi @ada")  # resolved via registry/callback
```

- Follows: `follow/unfollow/followers/following/is_mutual/mutuals`.
  Private accounts turn follows into requests
  (`pending_follow_requests`, `approve/deny_follow_request`); going
  public approves everything pending. `can_view(viewer, author)` is
  the content-visibility predicate (self, public, or approved
  follower; blocks always hide).
- Reactions: `like/love/laugh/wow/sad/angry`, one per user per post,
  toggle semantics; `reaction_counts` returns every type.
  Bookmarks: `bookmark/unbookmark/toggle_bookmark/bookmarks`
  (newest first; posts you can no longer view are hidden).
- Mentions: `parse_mentions` ignores emails and `` `code spans` `` /
  fenced blocks; `resolve_mentions` / `mentioned_user_ids` resolve
  via an explicit callback, the `register_user` username registry
  (case-insensitive), or the constructor's `username_resolver`.
- Feed is fan-out-on-read: posts by followed users, newest first,
  opaque cursor pagination, computed at call time so
  follow/unfollow/mute/block apply immediately. Own posts excluded.
- Blocks sever follows/requests both ways and forbid
  follow/react/bookmark/view in either direction (`BlockedError`).
  Mutes only hide the muted author from your feed.

Limits: single-process in-memory state — no persistence, no
cross-process fan-out, and fan-out-on-read scans all posts per feed
call (fine for alpha/small apps, not a timeline service). No post
editing, comments/threads, notifications, or username validation
beyond shape/uniqueness; the host app owns identity, storage and
abuse controls. Clock is injectable for tests.
