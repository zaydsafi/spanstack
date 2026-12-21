# Spanstack Social: follows, reactions, bookmarks, mentions, feed,
# blocks/mutes and private-account privacy over an in-memory graph.
#
#   social = SocialGraph(username_resolver=lambda name: db.lookup(name))
#   social.register_user("ada", username="ada", private=True)
#   social.follow("bob", "ada")          # -> FollowStatus.PENDING
#   social.approve_follow_request("ada", "bob")
#   post = social.create_post("ada", "hello @bob")
#   social.react("bob", post.id, "love")
#   page = social.feed("bob", limit=20)  # fan-out-on-read, cursor page
#
# Stdlib-only and process-local: user/post ids are opaque hashables
# owned by the host app; nothing here persists or talks to a network.
# Users are auto-registered (public) on first reference; call
# register_user()/set_private() to claim a username or go private.
from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "BlockedError",
    "FeedPage",
    "FollowStatus",
    "Mention",
    "NotVisibleError",
    "Post",
    "Reaction",
    "ReactionType",
    "SocialError",
    "SocialGraph",
    "UnknownPostError",
    "parse_mentions",
]

UserId = Hashable
PostId = Hashable


class SocialError(Exception):
    """Base error for social-graph misuse."""


class BlockedError(SocialError):
    """A block between the two users forbids this interaction."""


class NotVisibleError(SocialError):
    """The viewer may not see this (private) author's content."""


class UnknownPostError(SocialError):
    """No post with that id (or it was deleted)."""


class FollowStatus(StrEnum):
    NONE = "none"
    PENDING = "pending"
    FOLLOWING = "following"


class ReactionType(StrEnum):
    LIKE = "like"
    LOVE = "love"
    LAUGH = "laugh"
    WOW = "wow"
    SAD = "sad"
    ANGRY = "angry"


@dataclass(frozen=True)
class Post:
    id: PostId
    author_id: UserId
    content: str = ""
    created_at: float = 0.0
    # Internal monotonic sequence: stable feed ordering/cursors even
    # when several posts share one clock tick.
    seq: int = field(default=0, repr=False, compare=False)


@dataclass(frozen=True)
class Reaction:
    user_id: UserId
    post_id: PostId
    type: ReactionType
    created_at: float = 0.0


@dataclass(frozen=True)
class Mention:
    username: str
    user_id: UserId | None = None


@dataclass(frozen=True)
class FeedPage:
    items: tuple[Post, ...]
    next_cursor: str | None = None

    def __iter__(self):
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


# --- mentions ---------------------------------------------------------
# @username, but not the @ in an email (preceded by a word char, dot or
# another @) and not inside `code spans` / ```fenced blocks```.
_USERNAME = r"[A-Za-z0-9_][A-Za-z0-9_.\-]*[A-Za-z0-9_]|[A-Za-z0-9_]"
_MENTION_RE = re.compile(rf"(?<![\w.@])@({_USERNAME})")
_FENCED_RE = re.compile(r"```.*?```", re.DOTALL)
_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")


def parse_mentions(text: str) -> list[str]:
    """Usernames mentioned in *text*, de-duplicated, order preserved.

    Emails (``ada@example.com``) and mentions inside inline code spans
    or fenced code blocks are ignored. Usernames are returned as
    written (case preserved); resolution is case-insensitive.
    """
    if not text:
        return []
    stripped = _CODE_SPAN_RE.sub(" ", _FENCED_RE.sub(" ", text))
    seen: set[str] = set()
    result: list[str] = []
    for match in _MENTION_RE.finditer(stripped):
        name = match.group(1)
        key = name.lower()
        if key not in seen:
            seen.add(key)
            result.append(name)
    return result


class _User:
    __slots__ = ("id", "username", "private")

    def __init__(self, user_id: UserId) -> None:
        self.id = user_id
        self.username: str | None = None
        self.private = False


class SocialGraph:
    """In-memory social graph: follows, posts, reactions, feed.

    ``clock`` is injectable for tests. ``username_resolver`` maps a
    mentioned username to a user id (or ``None``); usernames claimed
    via :meth:`register_user` resolve without it, and the callback is
    consulted for names the registry does not know.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        username_resolver: Callable[[str], UserId | None] | None = None,
    ) -> None:
        self._clock = clock
        self._resolver = username_resolver
        self._lock = threading.RLock()
        self._users: dict[UserId, _User] = {}
        self._usernames: dict[str, UserId] = {}  # lowercased -> id
        self._following: dict[UserId, dict[UserId, float]] = {}
        self._followers: dict[UserId, dict[UserId, float]] = {}
        self._pending: dict[UserId, dict[UserId, float]] = {}  # target -> requesters
        self._blocks: dict[UserId, set[UserId]] = {}
        self._mutes: dict[UserId, set[UserId]] = {}
        self._posts: dict[PostId, Post] = {}
        self._reactions: dict[PostId, dict[UserId, Reaction]] = {}
        self._bookmarks: dict[UserId, dict[PostId, float]] = {}
        self._seq = 0

    # -- users / privacy ----------------------------------------------
    def _ensure(self, user_id: UserId) -> _User:
        user = self._users.get(user_id)
        if user is None:
            user = self._users[user_id] = _User(user_id)
        return user

    def register_user(
        self, user_id: UserId, *, username: str | None = None, private: bool = False
    ) -> None:
        """Claim *username* for *user_id* and/or set account privacy."""
        with self._lock:
            user = self._ensure(user_id)
            if username is not None:
                name = username.strip().lstrip("@")
                if not name or not re.fullmatch(_USERNAME, name):
                    raise SocialError(f"invalid username: {username!r}")
                owner = self._usernames.get(name.lower())
                if owner is not None and owner != user_id:
                    raise SocialError(f"username {name!r} is already taken")
                if user.username is not None:
                    self._usernames.pop(user.username.lower(), None)
                user.username = name
                self._usernames[name.lower()] = user_id
            if private:
                user.private = True

    def user_id_for_username(self, username: str) -> UserId | None:
        with self._lock:
            found = self._usernames.get(username.strip().lstrip("@").lower())
            if found is not None:
                return found
        if self._resolver is not None:
            return self._resolver(username.strip().lstrip("@"))
        return None

    def is_private(self, user_id: UserId) -> bool:
        with self._lock:
            return self._ensure(user_id).private

    def set_private(self, user_id: UserId, private: bool = True) -> None:
        """Toggle privacy. Going public approves all pending requests."""
        with self._lock:
            user = self._ensure(user_id)
            user.private = bool(private)
            if not private:
                for requester in list(self._pending.get(user_id, {})):
                    self._approve_locked(user_id, requester)

    def can_view(self, viewer_id: UserId, author_id: UserId) -> bool:
        """Content-visibility predicate for *author_id*'s content."""
        with self._lock:
            if viewer_id == author_id:
                return True
            if self._blocked_between(viewer_id, author_id):
                return False
            author = self._ensure(author_id)
            return not author.private or self.is_following(viewer_id, author_id)

    def can_view_post(self, viewer_id: UserId, post_id: PostId) -> bool:
        with self._lock:
            return self.can_view(viewer_id, self._post(post_id).author_id)

    # -- follows --------------------------------------------------------
    def follow(self, follower_id: UserId, target_id: UserId) -> FollowStatus:
        """Follow *target_id*; private targets yield ``PENDING``.

        Idempotent: re-following returns the current status.
        """
        with self._lock:
            if follower_id == target_id:
                raise SocialError("users cannot follow themselves")
            self._ensure(follower_id)
            target = self._ensure(target_id)
            if self._blocked_between(follower_id, target_id):
                raise BlockedError("a block forbids following this user")
            status = self.follow_status(follower_id, target_id)
            if status is not FollowStatus.NONE:
                return status
            if target.private:
                self._pending.setdefault(target_id, {})[follower_id] = self._clock()
                return FollowStatus.PENDING
            self._link_follow(follower_id, target_id)
            return FollowStatus.FOLLOWING

    def _link_follow(self, follower_id: UserId, target_id: UserId) -> None:
        now = self._clock()
        self._following.setdefault(follower_id, {})[target_id] = now
        self._followers.setdefault(target_id, {})[follower_id] = now

    def unfollow(self, follower_id: UserId, target_id: UserId) -> bool:
        """Remove a follow or a pending request. True if one existed."""
        with self._lock:
            existed = self._following.get(follower_id, {}).pop(target_id, None) is not None
            self._followers.get(target_id, {}).pop(follower_id, None)
            pending = self._pending.get(target_id, {}).pop(follower_id, None) is not None
            return existed or pending

    def follow_status(self, follower_id: UserId, target_id: UserId) -> FollowStatus:
        with self._lock:
            if target_id in self._following.get(follower_id, {}):
                return FollowStatus.FOLLOWING
            if follower_id in self._pending.get(target_id, {}):
                return FollowStatus.PENDING
            return FollowStatus.NONE

    def is_following(self, follower_id: UserId, target_id: UserId) -> bool:
        return self.follow_status(follower_id, target_id) is FollowStatus.FOLLOWING

    def followers(self, user_id: UserId) -> list[UserId]:
        """Follower ids, oldest follow first."""
        with self._lock:
            return list(self._followers.get(user_id, {}))

    def following(self, user_id: UserId) -> list[UserId]:
        with self._lock:
            return list(self._following.get(user_id, {}))

    def follower_count(self, user_id: UserId) -> int:
        with self._lock:
            return len(self._followers.get(user_id, {}))

    def following_count(self, user_id: UserId) -> int:
        with self._lock:
            return len(self._following.get(user_id, {}))

    def is_mutual(self, a: UserId, b: UserId) -> bool:
        return self.is_following(a, b) and self.is_following(b, a)

    def mutuals(self, user_id: UserId) -> list[UserId]:
        """Users who follow *user_id* and are followed back."""
        with self._lock:
            following = self._following.get(user_id, {})
            return [u for u in self._followers.get(user_id, {}) if u in following]

    # -- follow requests (private accounts) -----------------------------
    def pending_follow_requests(self, user_id: UserId) -> list[UserId]:
        """Requester ids awaiting *user_id*'s decision, oldest first."""
        with self._lock:
            return list(self._pending.get(user_id, {}))

    def outgoing_follow_requests(self, user_id: UserId) -> list[UserId]:
        with self._lock:
            return [t for t, reqs in self._pending.items() if user_id in reqs]

    def approve_follow_request(self, user_id: UserId, requester_id: UserId) -> bool:
        """Approve *requester_id*. False if no such request was pending."""
        with self._lock:
            return self._approve_locked(user_id, requester_id)

    def _approve_locked(self, user_id: UserId, requester_id: UserId) -> bool:
        if self._pending.get(user_id, {}).pop(requester_id, None) is None:
            return False
        if self._blocked_between(requester_id, user_id):
            return False  # request dropped; a block appeared meanwhile
        self._link_follow(requester_id, user_id)
        return True

    def deny_follow_request(self, user_id: UserId, requester_id: UserId) -> bool:
        with self._lock:
            return self._pending.get(user_id, {}).pop(requester_id, None) is not None

    # -- blocks / mutes ---------------------------------------------------
    def block(self, user_id: UserId, target_id: UserId) -> None:
        """Block *target_id*: severs follows/requests in both directions
        and forbids following or interacting (react/bookmark) either way."""
        with self._lock:
            if user_id == target_id:
                raise SocialError("users cannot block themselves")
            self._ensure(user_id)
            self._ensure(target_id)
            self._blocks.setdefault(user_id, set()).add(target_id)
            self.unfollow(user_id, target_id)
            self.unfollow(target_id, user_id)

    def unblock(self, user_id: UserId, target_id: UserId) -> bool:
        with self._lock:
            blocked = self._blocks.get(user_id, set())
            if target_id not in blocked:
                return False
            blocked.discard(target_id)
            return True

    def is_blocked(self, user_id: UserId, target_id: UserId) -> bool:
        """True if *user_id* has blocked *target_id* (one direction)."""
        with self._lock:
            return target_id in self._blocks.get(user_id, set())

    def blocked_users(self, user_id: UserId) -> list[UserId]:
        with self._lock:
            return sorted(self._blocks.get(user_id, set()), key=repr)

    def _blocked_between(self, a: UserId, b: UserId) -> bool:
        return self.is_blocked(a, b) or self.is_blocked(b, a)

    def mute(self, user_id: UserId, target_id: UserId) -> None:
        """Mute *target_id*: their posts vanish from *user_id*'s feed.
        Unlike a block, the follow (and their view of you) is untouched."""
        with self._lock:
            if user_id == target_id:
                raise SocialError("users cannot mute themselves")
            self._ensure(user_id)
            self._ensure(target_id)
            self._mutes.setdefault(user_id, set()).add(target_id)

    def unmute(self, user_id: UserId, target_id: UserId) -> bool:
        with self._lock:
            muted = self._mutes.get(user_id, set())
            if target_id not in muted:
                return False
            muted.discard(target_id)
            return True

    def is_muted(self, user_id: UserId, target_id: UserId) -> bool:
        with self._lock:
            return target_id in self._mutes.get(user_id, set())

    def muted_users(self, user_id: UserId) -> list[UserId]:
        with self._lock:
            return sorted(self._mutes.get(user_id, set()), key=repr)

    # -- posts ------------------------------------------------------------
    def create_post(
        self,
        author_id: UserId,
        content: str = "",
        *,
        post_id: PostId | None = None,
        created_at: float | None = None,
    ) -> Post:
        with self._lock:
            self._ensure(author_id)
            self._seq += 1
            pid: PostId = f"post-{self._seq}" if post_id is None else post_id
            if pid in self._posts:
                raise SocialError(f"duplicate post id: {pid!r}")
            post = Post(
                id=pid,
                author_id=author_id,
                content=content,
                created_at=self._clock() if created_at is None else created_at,
                seq=self._seq,
            )
            self._posts[pid] = post
            return post

    def _post(self, post_id: PostId) -> Post:
        post = self._posts.get(post_id)
        if post is None:
            raise UnknownPostError(f"unknown post: {post_id!r}")
        return post

    def get_post(self, post_id: PostId, *, viewer_id: UserId | None = None) -> Post:
        """Fetch a post; with *viewer_id*, privacy/blocks are enforced."""
        with self._lock:
            post = self._post(post_id)
            if viewer_id is not None:
                self._require_can_interact(viewer_id, post)
            return post

    def delete_post(self, author_id: UserId, post_id: PostId) -> bool:
        """Delete own post (and its reactions/bookmarks)."""
        with self._lock:
            post = self._posts.get(post_id)
            if post is None or post.author_id != author_id:
                return False
            del self._posts[post_id]
            self._reactions.pop(post_id, None)
            for marks in self._bookmarks.values():
                marks.pop(post_id, None)
            return True

    def posts_by(self, author_id: UserId, *, viewer_id: UserId | None = None) -> list[Post]:
        """Author's posts, newest first (privacy enforced for viewers)."""
        with self._lock:
            if viewer_id is not None and not self.can_view(viewer_id, author_id):
                raise NotVisibleError("this account is private")
            posts = [p for p in self._posts.values() if p.author_id == author_id]
            return sorted(posts, key=lambda p: (p.created_at, p.seq), reverse=True)

    def _require_can_interact(self, user_id: UserId, post: Post) -> None:
        if user_id != post.author_id and self._blocked_between(user_id, post.author_id):
            raise BlockedError("a block forbids interacting with this user")
        if not self.can_view(user_id, post.author_id):
            raise NotVisibleError("this account is private")

    # -- reactions ----------------------------------------------------------
    def react(
        self, user_id: UserId, post_id: PostId, reaction: ReactionType | str = ReactionType.LIKE
    ) -> Reaction | None:
        """Toggle a typed reaction: same type again removes it (returns
        ``None``), a different type replaces the user's previous one."""
        with self._lock:
            post = self._post(post_id)
            self._require_can_interact(user_id, post)
            try:
                rtype = ReactionType(reaction)
            except ValueError:
                raise SocialError(f"unknown reaction type: {reaction!r}") from None
            per_post = self._reactions.setdefault(post_id, {})
            existing = per_post.get(user_id)
            if existing is not None and existing.type is rtype:
                del per_post[user_id]
                return None
            record = Reaction(
                user_id=user_id, post_id=post_id, type=rtype, created_at=self._clock()
            )
            per_post[user_id] = record
            return record

    # Familiar alias: toggle semantics are the point.
    toggle_reaction = react

    def like(self, user_id: UserId, post_id: PostId) -> Reaction | None:
        return self.react(user_id, post_id, ReactionType.LIKE)

    def remove_reaction(self, user_id: UserId, post_id: PostId) -> bool:
        with self._lock:
            self._post(post_id)
            return self._reactions.get(post_id, {}).pop(user_id, None) is not None

    def user_reaction(self, user_id: UserId, post_id: PostId) -> ReactionType | None:
        with self._lock:
            record = self._reactions.get(post_id, {}).get(user_id)
            return record.type if record else None

    def reactions(self, post_id: PostId) -> list[Reaction]:
        with self._lock:
            self._post(post_id)
            return list(self._reactions.get(post_id, {}).values())

    def reaction_counts(self, post_id: PostId) -> dict[ReactionType, int]:
        """Count per type; every type is present (zero when unused)."""
        with self._lock:
            self._post(post_id)
            counts = dict.fromkeys(ReactionType, 0)
            for record in self._reactions.get(post_id, {}).values():
                counts[record.type] += 1
            return counts

    def reaction_count(self, post_id: PostId) -> int:
        with self._lock:
            self._post(post_id)
            return len(self._reactions.get(post_id, {}))

    # -- bookmarks ------------------------------------------------------------
    def bookmark(self, user_id: UserId, post_id: PostId) -> bool:
        """Bookmark a visible post. True if newly bookmarked."""
        with self._lock:
            post = self._post(post_id)
            self._require_can_interact(user_id, post)
            marks = self._bookmarks.setdefault(user_id, {})
            if post_id in marks:
                return False
            marks[post_id] = self._clock()
            return True

    def unbookmark(self, user_id: UserId, post_id: PostId) -> bool:
        with self._lock:
            return self._bookmarks.get(user_id, {}).pop(post_id, None) is not None

    def toggle_bookmark(self, user_id: UserId, post_id: PostId) -> bool:
        """Toggle; returns the new bookmarked state."""
        with self._lock:
            if self.is_bookmarked(user_id, post_id):
                self.unbookmark(user_id, post_id)
                return False
            self.bookmark(user_id, post_id)
            return True

    def is_bookmarked(self, user_id: UserId, post_id: PostId) -> bool:
        with self._lock:
            return post_id in self._bookmarks.get(user_id, {})

    def bookmarks(self, user_id: UserId) -> list[Post]:
        """Bookmarked posts, most recently bookmarked first. Posts the
        user can no longer view (blocked/privatised) are hidden."""
        with self._lock:
            marks = self._bookmarks.get(user_id, {})
            posts = [
                self._posts[pid]
                for pid in reversed(list(marks))
                if pid in self._posts and self.can_view(user_id, self._posts[pid].author_id)
            ]
            return posts

    # -- mentions ---------------------------------------------------------------
    def resolve_mentions(
        self,
        text: str,
        resolver: Callable[[str], UserId | None] | None = None,
    ) -> list[Mention]:
        """Parse mentions and resolve each to a user id where possible.

        Resolution order: the explicit *resolver*, else the username
        registry, else the constructor's ``username_resolver``.
        Unresolved mentions keep ``user_id=None``.
        """
        mentions: list[Mention] = []
        for name in parse_mentions(text):
            if resolver is not None:
                user_id: Any = resolver(name)
            else:
                user_id = self.user_id_for_username(name)
            mentions.append(Mention(username=name, user_id=user_id))
        return mentions

    def mentioned_user_ids(
        self, text: str, resolver: Callable[[str], UserId | None] | None = None
    ) -> list[UserId]:
        """Resolved mentioned ids only, de-duplicated, order preserved."""
        seen: set[UserId] = set()
        result: list[UserId] = []
        for mention in self.resolve_mentions(text, resolver):
            if mention.user_id is not None and mention.user_id not in seen:
                seen.add(mention.user_id)
                result.append(mention.user_id)
        return result

    # -- feed (fan-out-on-read) --------------------------------------------------
    def feed(self, user_id: UserId, *, limit: int = 20, cursor: str | None = None) -> FeedPage:
        """Posts by followed users, newest first, cursor-paginated.

        Fan-out-on-read: computed from the follow graph at call time,
        so follows/unfollows/mutes/blocks take effect immediately.
        Muted and blocked authors are hidden; own posts are excluded.
        Pass ``page.next_cursor`` back as *cursor* for the next page.
        """
        if limit < 1:
            raise SocialError("feed limit must be >= 1")
        with self._lock:
            authors = set(self._following.get(user_id, {}))
            authors -= self._mutes.get(user_id, set())
            authors = {a for a in authors if not self._blocked_between(user_id, a)}
            posts = [p for p in self._posts.values() if p.author_id in authors]
            posts.sort(key=lambda p: (p.created_at, p.seq), reverse=True)
            if cursor is not None:
                bound = _decode_cursor(cursor)
                posts = [p for p in posts if (p.created_at, p.seq) < bound]
            page = posts[:limit]
            next_cursor = _encode_cursor(page[-1]) if len(posts) > limit and page else None
            return FeedPage(items=tuple(page), next_cursor=next_cursor)


def _encode_cursor(post: Post) -> str:
    raw = json.dumps([post.created_at, post.seq]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[float, int]:
    try:
        created_at, seq = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return float(created_at), int(seq)
    except Exception:
        raise SocialError(f"invalid feed cursor: {cursor!r}") from None
