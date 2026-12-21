import pytest
from spanstack_social import (
    BlockedError,
    FollowStatus,
    NotVisibleError,
    ReactionType,
    SocialError,
    SocialGraph,
    UnknownPostError,
    parse_mentions,
)


@pytest.fixture
def clock():
    state = {"now": 1000.0}

    def tick(step=1.0):
        state["now"] += step
        return state["now"]

    tick.state = state
    return tick


@pytest.fixture
def social(clock):
    return SocialGraph(clock=lambda: clock.state["now"])


# -- follows ------------------------------------------------------------
def test_follow_and_lists(social):
    assert social.follow("ada", "bob") is FollowStatus.FOLLOWING
    assert social.is_following("ada", "bob")
    assert social.followers("bob") == ["ada"]
    assert social.following("ada") == ["bob"]
    assert social.follower_count("bob") == 1
    assert social.following_count("ada") == 1


def test_follow_idempotent_and_self_follow_rejected(social):
    social.follow("ada", "bob")
    assert social.follow("ada", "bob") is FollowStatus.FOLLOWING
    assert social.follower_count("bob") == 1
    with pytest.raises(SocialError):
        social.follow("ada", "ada")


def test_unfollow(social):
    social.follow("ada", "bob")
    assert social.unfollow("ada", "bob") is True
    assert social.unfollow("ada", "bob") is False
    assert social.follow_status("ada", "bob") is FollowStatus.NONE
    assert social.followers("bob") == []


def test_mutual(social):
    social.follow("ada", "bob")
    assert not social.is_mutual("ada", "bob")
    social.follow("bob", "ada")
    social.follow("cy", "ada")
    assert social.is_mutual("ada", "bob")
    assert social.mutuals("ada") == ["bob"]


def test_follow_order_oldest_first(social, clock):
    social.follow("a", "star")
    clock()
    social.follow("b", "star")
    assert social.followers("star") == ["a", "b"]


# -- private accounts -----------------------------------------------------
def test_private_follow_request_approve(social):
    social.register_user("ada", private=True)
    assert social.follow("bob", "ada") is FollowStatus.PENDING
    assert not social.is_following("bob", "ada")
    assert social.pending_follow_requests("ada") == ["bob"]
    assert social.outgoing_follow_requests("bob") == ["ada"]
    assert social.approve_follow_request("ada", "bob") is True
    assert social.is_following("bob", "ada")
    assert social.pending_follow_requests("ada") == []


def test_private_follow_request_deny(social):
    social.set_private("ada")
    social.follow("bob", "ada")
    assert social.deny_follow_request("ada", "bob") is True
    assert social.deny_follow_request("ada", "bob") is False
    assert social.follow_status("bob", "ada") is FollowStatus.NONE
    # Denied users may ask again.
    assert social.follow("bob", "ada") is FollowStatus.PENDING


def test_unfollow_cancels_pending_request(social):
    social.set_private("ada")
    social.follow("bob", "ada")
    assert social.unfollow("bob", "ada") is True
    assert social.pending_follow_requests("ada") == []


def test_going_public_approves_pending(social):
    social.set_private("ada")
    social.follow("bob", "ada")
    social.follow("cy", "ada")
    social.set_private("ada", False)
    assert social.is_following("bob", "ada")
    assert social.is_following("cy", "ada")
    assert not social.is_private("ada")


def test_can_view_privacy(social):
    social.set_private("ada")
    assert social.can_view("ada", "ada")
    assert not social.can_view("bob", "ada")
    social.follow("bob", "ada")
    assert not social.can_view("bob", "ada")  # still pending
    social.approve_follow_request("ada", "bob")
    assert social.can_view("bob", "ada")
    assert social.can_view("anyone", "public-user")


# -- blocks / mutes ---------------------------------------------------------
def test_block_severs_follows_both_ways(social):
    social.follow("ada", "bob")
    social.follow("bob", "ada")
    social.block("ada", "bob")
    assert not social.is_following("ada", "bob")
    assert not social.is_following("bob", "ada")
    assert social.is_blocked("ada", "bob")
    assert not social.is_blocked("bob", "ada")
    assert social.blocked_users("ada") == ["bob"]


def test_blocked_cannot_follow_either_direction(social):
    social.block("ada", "bob")
    with pytest.raises(BlockedError):
        social.follow("bob", "ada")
    with pytest.raises(BlockedError):
        social.follow("ada", "bob")
    assert social.unblock("ada", "bob") is True
    assert social.follow("bob", "ada") is FollowStatus.FOLLOWING


def test_block_clears_pending_request(social):
    social.set_private("ada")
    social.follow("bob", "ada")
    social.block("ada", "bob")
    assert social.pending_follow_requests("ada") == []


def test_blocked_cannot_react_or_bookmark_or_view(social):
    post = social.create_post("ada", "hi")
    social.block("ada", "bob")
    assert not social.can_view("bob", "ada")
    with pytest.raises(BlockedError):
        social.react("bob", post.id)
    with pytest.raises(BlockedError):
        social.bookmark("bob", post.id)
    with pytest.raises(BlockedError):
        social.get_post(post.id, viewer_id="bob")


def test_mute_hides_from_feed_but_keeps_follow(social, clock):
    social.follow("ada", "bob")
    social.follow("ada", "cy")
    social.create_post("bob", "from bob")
    clock()
    social.create_post("cy", "from cy")
    social.mute("ada", "bob")
    assert social.is_muted("ada", "bob")
    assert social.muted_users("ada") == ["bob"]
    assert social.is_following("ada", "bob")
    assert [p.content for p in social.feed("ada")] == ["from cy"]
    assert social.unmute("ada", "bob") is True
    assert len(social.feed("ada")) == 2


# -- posts / reactions ---------------------------------------------------------
def test_create_and_get_post(social):
    post = social.create_post("ada", "hello", post_id="p1", created_at=42.0)
    assert social.get_post("p1") == post
    with pytest.raises(SocialError):
        social.create_post("ada", "dupe", post_id="p1")
    with pytest.raises(UnknownPostError):
        social.get_post("nope")


def test_delete_post_removes_reactions_and_bookmarks(social):
    post = social.create_post("ada", "hi")
    social.react("bob", post.id)
    social.bookmark("bob", post.id)
    assert social.delete_post("bob", post.id) is False  # not the author
    assert social.delete_post("ada", post.id) is True
    assert social.bookmarks("bob") == []
    with pytest.raises(UnknownPostError):
        social.reaction_counts(post.id)


def test_reaction_toggle_and_replace(social):
    post = social.create_post("ada", "hi")
    record = social.react("bob", post.id, "love")
    assert record.type is ReactionType.LOVE
    assert social.user_reaction("bob", post.id) is ReactionType.LOVE
    # Different type replaces.
    social.react("bob", post.id, ReactionType.LAUGH)
    assert social.reaction_count(post.id) == 1
    assert social.user_reaction("bob", post.id) is ReactionType.LAUGH
    # Same type toggles off.
    assert social.react("bob", post.id, "laugh") is None
    assert social.reaction_count(post.id) == 0


def test_reaction_counts_all_types(social):
    post = social.create_post("ada", "hi")
    social.like("bob", post.id)
    social.like("cy", post.id)
    social.react("dee", post.id, "wow")
    counts = social.reaction_counts(post.id)
    assert counts[ReactionType.LIKE] == 2
    assert counts[ReactionType.WOW] == 1
    assert counts[ReactionType.ANGRY] == 0
    assert len(social.reactions(post.id)) == 3
    assert social.remove_reaction("bob", post.id) is True
    assert counts is not social.reaction_counts(post.id)


def test_reaction_unknown_type_and_private_post(social):
    social.set_private("ada")
    post = social.create_post("ada", "secret")
    with pytest.raises(NotVisibleError):
        social.react("bob", post.id)
    public = social.create_post("cy", "open")
    with pytest.raises(SocialError):
        social.react("bob", public.id, "meh")


# -- bookmarks ------------------------------------------------------------------
def test_bookmark_toggle_and_order(social, clock):
    one = social.create_post("ada", "one")
    clock()
    two = social.create_post("ada", "two")
    assert social.bookmark("bob", one.id) is True
    assert social.bookmark("bob", one.id) is False
    clock()
    assert social.toggle_bookmark("bob", two.id) is True
    assert [p.id for p in social.bookmarks("bob")] == [two.id, one.id]
    assert social.toggle_bookmark("bob", two.id) is False
    assert social.is_bookmarked("bob", one.id)
    assert social.unbookmark("bob", one.id) is True


def test_bookmarks_hidden_after_block(social):
    post = social.create_post("ada", "hi")
    social.bookmark("bob", post.id)
    social.block("ada", "bob")
    assert social.bookmarks("bob") == []


# -- mentions ---------------------------------------------------------------------
def test_parse_mentions_basic_and_dedupe():
    assert parse_mentions("hi @ada and @Bob, cc @ada") == ["ada", "Bob"]
    assert parse_mentions("no mentions here") == []
    assert parse_mentions("") == []
    assert parse_mentions("@ada.bob-x said @cy_1") == ["ada.bob-x", "cy_1"]


def test_parse_mentions_ignores_emails():
    assert parse_mentions("mail ada@example.com or @real") == ["real"]
    assert parse_mentions("a.b@host and x@y") == []


def test_parse_mentions_ignores_code_spans():
    assert parse_mentions("run `@ada` then ping @bob") == ["bob"]
    text = "```\n@ada in fence\n```\n@bob outside"
    assert parse_mentions(text) == ["bob"]


def test_resolve_mentions_via_registry(social):
    social.register_user(7, username="Ada")
    mentions = social.resolve_mentions("hi @ada and @ghost")
    assert [(m.username, m.user_id) for m in mentions] == [("ada", 7), ("ghost", None)]
    assert social.mentioned_user_ids("hi @ADA") == [7]
    assert social.user_id_for_username("@ada") == 7


def test_resolve_mentions_via_callback():
    social = SocialGraph(username_resolver=lambda name: {"ada": 1}.get(name.lower()))
    assert social.mentioned_user_ids("@ada @bob") == [1]
    # Explicit resolver wins over registry/constructor.
    social.register_user(9, username="ada")
    assert social.mentioned_user_ids("@ada", resolver=lambda name: 5) == [5]


def test_username_taken_and_invalid(social):
    social.register_user(1, username="ada")
    with pytest.raises(SocialError):
        social.register_user(2, username="ADA")
    with pytest.raises(SocialError):
        social.register_user(3, username="not a name!")
    social.register_user(1, username="ada2")  # rename frees the old name
    assert social.user_id_for_username("ada") is None
    assert social.user_id_for_username("ada2") == 1


# -- feed ----------------------------------------------------------------------------
def test_feed_followed_only_reverse_chrono(social, clock):
    social.follow("ada", "bob")
    social.create_post("bob", "old")
    clock()
    social.create_post("cy", "not followed")
    clock()
    social.create_post("bob", "new")
    social.create_post("ada", "own post excluded")
    assert [p.content for p in social.feed("ada")] == ["new", "old"]


def test_feed_cursor_pagination(social, clock):
    social.follow("ada", "bob")
    for i in range(5):
        social.create_post("bob", f"post {i}")
        clock()
    page1 = social.feed("ada", limit=2)
    assert [p.content for p in page1] == ["post 4", "post 3"]
    assert page1.next_cursor is not None
    page2 = social.feed("ada", limit=2, cursor=page1.next_cursor)
    assert [p.content for p in page2] == ["post 2", "post 1"]
    page3 = social.feed("ada", limit=2, cursor=page2.next_cursor)
    assert [p.content for p in page3] == ["post 0"]
    assert page3.next_cursor is None


def test_feed_same_timestamp_stable_order(social):
    social.follow("ada", "bob")
    for i in range(3):
        social.create_post("bob", f"p{i}", created_at=5.0)
    page = social.feed("ada", limit=2)
    rest = social.feed("ada", limit=2, cursor=page.next_cursor)
    assert [p.content for p in page] + [p.content for p in rest] == ["p2", "p1", "p0"]


def test_feed_reflects_unfollow_and_private(social):
    social.set_private("bob")
    social.follow("ada", "bob")
    social.create_post("bob", "secret")
    assert social.feed("ada").items == ()  # pending: not followed yet
    social.approve_follow_request("bob", "ada")
    assert len(social.feed("ada")) == 1
    social.unfollow("ada", "bob")
    assert social.feed("ada").items == ()


def test_feed_bad_cursor_and_limit(social):
    with pytest.raises(SocialError):
        social.feed("ada", cursor="not-a-cursor!!")
    with pytest.raises(SocialError):
        social.feed("ada", limit=0)


def test_posts_by_privacy(social):
    social.set_private("ada")
    social.create_post("ada", "one")
    with pytest.raises(NotVisibleError):
        social.posts_by("ada", viewer_id="bob")
    assert len(social.posts_by("ada", viewer_id="ada")) == 1
    assert social.can_view_post("ada", social.posts_by("ada")[0].id)
