"""Relationships: belongs/has one/has many/m2m, eager + lazy loading."""

from spanstack_orm import (
    BelongsTo,
    HasMany,
    HasOne,
    IntegerField,
    ManyToMany,
    Model,
    StringField,
)


def make_blog():
    class Author(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        posts = HasMany("Post", foreign_key="author_id")
        profile = HasOne("Profile", foreign_key="author_id")

    class Profile(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        author_id = IntegerField(nullable=True)
        bio = StringField(nullable=True)
        author = BelongsTo(Author, foreign_key="author_id")

    class Post(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        author_id = IntegerField(nullable=True)
        title = StringField()
        author = BelongsTo(Author, foreign_key="author_id")
        tags = ManyToMany("Tag", pivot_table="post_tag", pivot_columns=["note"])
        comments = HasMany("Comment", foreign_key="post_id")

    class Comment(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        post_id = IntegerField(nullable=True)
        body = StringField()
        post = BelongsTo(Post, foreign_key="post_id")

    class Tag(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        label = StringField()
        posts = ManyToMany(Post, pivot_table="post_tag", pivot_columns=["note"])

    for model in (Author, Profile, Post, Comment, Tag):
        model.create_table()
    Post.tags.create_pivot_table()
    return Author, Profile, Post, Comment, Tag


def test_belongs_to_has_one_has_many_lazy(db):
    Author, Profile, Post, Comment, Tag = make_blog()
    ada = Author.create(name="Ada")
    profile = ada.profile  # lazy, none yet
    assert profile is None
    ada.profile = Profile(bio="first programmer")
    assert Author.find(ada.id).profile.bio == "first programmer"

    post = ada.posts.create(title="Notes")
    assert post.author_id == ada.id
    assert post.author == ada  # lazy belongs_to
    orphan = Post.create(title="Orphan")
    assert orphan.author is None
    orphan.author = ada
    assert orphan.author_id == ada.id
    orphan.save()
    assert [p.title for p in ada.posts] == ["Notes", "Orphan"]
    assert ada.posts.count() == 2  # cached after load
    fresh = Author.find(ada.id)
    assert [p.title for p in fresh.posts.all()] == ["Notes", "Orphan"]
    assert fresh.posts.where("title", "Orphan").count() == 1
    assert fresh.posts.where("title", "Orphan").first().id == orphan.id


def test_eager_loading_query_count(db):
    Author, Profile, Post, Comment, Tag = make_blog()
    for i in range(5):
        author = Author.create(name=f"Author {i}")
        author.posts.create(title=f"Post {i}a")
        author.posts.create(title=f"Post {i}b")

    conn = Author.get_connection()
    conn.reset_query_log()
    authors = Author.query().with_("posts").get()
    assert conn.query_count == 2  # 1 for authors + 1 batched for posts
    assert all(len(author.posts) == 2 for author in authors)
    assert conn.query_count == 2  # cached access adds no queries

    conn.reset_query_log()
    posts = Post.query().with_("author").get()
    assert conn.query_count == 2
    assert all(post.author is not None for post in posts)

    conn.reset_query_log()
    counted = Author.query().with_count("posts").get()
    assert conn.query_count == 2
    assert all(author.posts_count == 2 for author in counted)


def test_nested_eager_loading(db):
    Author, Profile, Post, Comment, Tag = make_blog()
    ada = Author.create(name="Ada")
    post = ada.posts.create(title="Notes")
    post.comments.create(body="great")
    post.comments.create(body="thanks")

    conn = Author.get_connection()
    conn.reset_query_log()
    authors = Author.query().with_("posts.comments").get()
    assert conn.query_count == 3  # authors + posts + comments
    assert [c.body for c in authors[0].posts[0].comments] == ["great", "thanks"]


def test_many_to_many_attach_detach_sync_pivot(db):
    Author, Profile, Post, Comment, Tag = make_blog()
    post = Post.create(title="Notes")
    python = Tag.create(label="python")
    orm = Tag.create(label="orm")
    extra = Tag.create(label="extra")

    post.tags.attach(python, {"note": "primary"})
    post.tags.attach([orm.id, extra])
    assert sorted(t.label for t in post.tags.all()) == ["extra", "orm", "python"]
    by_label = {t.label: t for t in post.tags.all()}
    assert by_label["python"].pivot == {"note": "primary"}

    result = post.tags.sync({python.id: {"note": "updated"}, orm.id: {}})
    assert result["detached"] == [extra.id]
    assert sorted(t.label for t in post.tags.all()) == ["orm", "python"]
    assert {t.label: t.pivot for t in post.tags.all()}["python"] == {"note": "updated"}

    toggled = post.tags.toggle([python, extra])
    assert toggled["detached"] == [python.id] and toggled["attached"] == [extra.id]
    assert sorted(t.label for t in post.tags.all()) == ["extra", "orm"]

    # Reverse side + eager loading m2m in one batched query.
    assert [p.title for p in orm.posts.all()] == ["Notes"]
    conn = Post.get_connection()
    conn.reset_query_log()
    posts = Post.query().with_("tags").get()
    assert conn.query_count == 2
    assert sorted(t.label for t in posts[0].tags) == ["extra", "orm"]

    assert post.tags.detach() == 2
    assert post.tags.all() == []

    # Hard delete detaches pivot rows.
    post.tags.attach(python)
    post.delete()
    assert python.posts.all() == []
