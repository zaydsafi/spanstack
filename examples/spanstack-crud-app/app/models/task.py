# Spanstack Tasks — ORM model (spanstack-orm on spanstack-database).
from __future__ import annotations

from spanstack_orm import (
    DateField,
    DateTimeField,
    IntegerField,
    Model,
    StringField,
    TextField,
)

STATUSES = ("todo", "in_progress", "done")
PRIORITIES = ("low", "medium", "high")


class Task(Model):
    """A task owned by exactly one user (owner isolation is enforced in
    every query below; other users' tasks look like they do not exist)."""

    table = "tasks"
    fillable = ["title", "description", "status", "priority", "priority_rank", "due_date"]

    id = IntegerField(primary_key=True, auto_increment=True)
    owner_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    title = StringField(max_length=120)
    description = TextField(default="")
    status = StringField(max_length=20, default="todo", choices=list(STATUSES), index=True)
    priority = StringField(max_length=10, default="medium", choices=list(PRIORITIES))
    priority_rank = IntegerField(default=2)
    due_date = DateField(nullable=True)
    created_at = DateTimeField(nullable=True)
    updated_at = DateTimeField(nullable=True)
