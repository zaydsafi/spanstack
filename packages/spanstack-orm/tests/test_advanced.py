"""Soft deletes, optimistic locking, events, validation, polymorphic,
UUID/ULID keys, where_json."""

import pytest
from spanstack_orm import (
    IntegerField,
    JsonField,
    Model,
    MorphMany,
    MorphTo,
    StaleModelError,
    StringField,
    UlidField,
    UuidField,
    ulid,
)
from spanstack_validation import Integer, Schema, String, ValidationError


def test_soft_deletes(db):
    class Post(Model):
        soft_deletes = True
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()

    Post.create_table()
    keep = Post.create(title="keep")
    gone = Post.create(title="gone")
    assert gone.delete() is True
    assert gone.is_trashed
    assert Post.count() == 1
    assert Post.find(gone.id) is None
    assert Post.with_trashed().count() == 2
    assert [p.title for p in Post.only_trashed().get()] == ["gone"]
    assert Post.query().only_trashed().first().id == gone.id

    trashed = Post.with_trashed().find(gone.id)
    assert trashed.restore() is True
    assert Post.count() == 2

    gone.refresh()
    gone.delete()
    assert Post.query().with_trashed().where("title", "gone").delete() == 1
    # Query delete is soft-aware even with_trashed; force_delete removes.
    assert Post.with_trashed().count() == 2
    assert Post.only_trashed().force_delete() == 1
    assert Post.with_trashed().count() == 1
    assert keep.delete() is True
    assert keep.force_delete() is True
    assert Post.with_trashed().count() == 0


def test_optimistic_locking(db):
    class Document(Model):
        version_field = "version"
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()

    Document.create_table()
    doc = Document.create(title="v1")
    assert doc.version == 1
    first = Document.find(doc.id)
    second = Document.find(doc.id)
    first.title = "first wins"
    first.save()
    assert first.version == 2
    second.title = "second loses"
    with pytest.raises(StaleModelError):
        second.save()
    assert Document.find(doc.id).title == "first wins"


def test_events_and_cancellation(db):
    class Post(Model):
        soft_deletes = True
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()

    Post.create_table()
    seen = []
    for event in (
        "creating",
        "created",
        "updating",
        "updated",
        "saving",
        "saved",
        "deleting",
        "deleted",
        "restoring",
        "restored",
    ):
        Post.on(event, lambda model, e=event: seen.append(e))

    post = Post.create(title="hello")
    post.title = "world"
    post.save()
    post.delete()
    post.restore()
    assert seen == [
        "saving",
        "creating",
        "created",
        "saved",
        "saving",
        "updating",
        "updated",
        "saved",
        "deleting",
        "deleted",
        "restoring",
        "restored",
    ]

    class Guard:
        def creating(self, model):
            return False if model.title == "blocked" else None

    Post.observe(Guard())
    blocked = Post(title="blocked")
    assert blocked.save() is False
    assert blocked.id is None
    assert Post.where("title", "blocked").count() == 0

    Post.on("deleting", lambda model: False)
    assert post.delete() is False
    assert Post.find(post.id) is not None


def test_validation_on_save(db):
    class User(Model):
        validate_on_save = True
        rules = Schema({"name": String(min_length=2), "age": Integer(min_value=0)})
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        age = IntegerField(default=0)

    User.create_table()
    assert User.create(name="Ada", age=36).id == 1
    with pytest.raises(ValidationError) as excinfo:
        User.create(name="A", age=-1)
    assert "name" in excinfo.value.errors and "age" in excinfo.value.errors
    assert User.count() == 1

    class DictRules(Model):
        validate_on_save = True
        rules = {"name": String(min_length=3)}
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()

    DictRules.create_table()
    with pytest.raises(ValidationError):
        DictRules.create(name="ab")


def test_polymorphic_morph_many_and_morph_to(db):
    class Post(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()
        comments = MorphMany("Comment", "commentable")

    class Video(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()
        comments = MorphMany("Comment", "commentable")

    class Comment(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        body = StringField()
        commentable_id = IntegerField(nullable=True)
        commentable_type = StringField(nullable=True)
        commentable = MorphTo("commentable", types={"post": Post, "video": Video})

    for model in (Post, Video, Comment):
        model.create_table()
    post = Post.create(title="post")
    video = Video.create(title="video")
    c1 = post.comments.create(body="on post")
    c2 = video.comments.create(body="on video")
    assert c1.commentable_type == "post" and c2.commentable_type == "video"
    assert [c.body for c in post.comments.all()] == ["on post"]
    assert Comment.find(c1.id).commentable == post
    assert Comment.find(c2.id).commentable == video

    # Assignment records the mapped type string.
    c3 = Comment(body="assigned")
    c3.commentable = video
    assert c3.commentable_type == "video" and c3.commentable_id == video.id
    c3.save()
    assert Comment.find(c3.id).commentable == video

    # Eager loading both directions.
    conn = Post.get_connection()
    conn.reset_query_log()
    posts = Post.query().with_("comments").get()
    assert conn.query_count == 2
    assert [c.body for c in posts[0].comments] == ["on post"]
    comments = Comment.query().with_("commentable").order_by("id").get()
    assert comments[0].commentable == post
    assert comments[1].commentable == video


def test_uuid_and_ulid_primary_keys(db):
    class ApiKey(Model):
        id = UuidField(primary_key=True)
        label = StringField()

    ApiKey.create_table()
    key = ApiKey.create(label="main")
    assert key.id is not None
    assert ApiKey.find(key.id) == key
    assert ApiKey.find(str(key.id)) == key

    class Event(Model):
        id = UlidField(primary_key=True)
        name = StringField()

    Event.create_table()
    first = Event.create(name="first")
    second = Event.create(name="second")
    assert len(first.id) == 26 and first.id < second.id  # time-ordered
    assert Event.find(first.id) == first

    values = [ulid() for _ in range(100)]
    assert len(set(values)) == 100
    assert values == sorted(values)  # monotonic
    assert all(len(v) == 26 for v in values)


def test_where_json(db):
    class Setting(Model):
        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        config = JsonField(nullable=True)

    Setting.create_table()
    Setting.create(name="a", config={"theme": "dark", "limits": {"max": 5}})
    Setting.create(name="b", config={"theme": "light", "limits": {"max": 9}})
    assert [s.name for s in Setting.query().where_json("config", "theme", "dark").get()] == ["a"]
    assert Setting.query().where_json("config", "limits.max", 9).count() == 1
    assert Setting.query().where_json("config", "theme", "missing").count() == 0
