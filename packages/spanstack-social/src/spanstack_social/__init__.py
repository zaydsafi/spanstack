"""Spanstack Social: follows, reactions, bookmarks, mentions, feed.

In-memory social graph with private-account follow requests,
blocks/mutes and a fan-out-on-read activity feed. User/post ids are
opaque hashables owned by the host app.
"""

from spanstack_social.core import (
    BlockedError,
    FeedPage,
    FollowStatus,
    Mention,
    NotVisibleError,
    Post,
    Reaction,
    ReactionType,
    SocialError,
    SocialGraph,
    UnknownPostError,
    parse_mentions,
)

__version__ = "0.22.0-alpha"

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
    "__version__",
    "parse_mentions",
]
