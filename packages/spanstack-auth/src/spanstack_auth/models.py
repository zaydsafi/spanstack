# Auth models (ORM) + RBAC tables.
#
# Tables: users, roles, permissions, role_user, permission_role,
# refresh_tokens (hashed), api_tokens (hashed + abilities),
# auth_action_tokens (hashed, single-use reset/verification tokens).
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

from spanstack_orm import (
    BooleanField,
    DateTimeField,
    IntegerField,
    JsonField,
    Model,
    StringField,
    TextField,
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class AuthUserMixin:
    """RBAC helpers for a user model with an ``id`` primary key."""

    id: Any

    def role_names(self) -> list[str]:
        cached = getattr(self, "_role_names_cache", None)
        if cached is not None:
            return list(cached)
        names: list[str] = []
        for link in RoleUser.query().where("user_id", self.id).get():
            role = cast(Role | None, Role.find(link.role_id))
            if role is not None:
                names.append(str(role.name))
        object.__setattr__(self, "_role_names_cache", names)
        return list(names)

    def permission_names(self) -> list[str]:
        cached = getattr(self, "_permission_names_cache", None)
        if cached is not None:
            return list(cached)
        names: set[str] = set()
        for link in RoleUser.query().where("user_id", self.id).get():
            for grant in PermissionRole.query().where("role_id", link.role_id).get():
                permission = cast(Permission | None, Permission.find(grant.permission_id))
                if permission is not None:
                    names.add(str(permission.name))
        result = sorted(names)
        object.__setattr__(self, "_permission_names_cache", result)
        return list(result)

    def has_role(self, role: str) -> bool:
        return role in self.role_names()

    def has_any_role(self, *roles: str) -> bool:
        return any(self.has_role(role) for role in roles)

    def has_permission(self, permission: str) -> bool:
        granted = self.permission_names()
        if permission in granted or "*" in granted:
            return True
        # Resource wildcard: "posts.*" grants "posts.create".
        resource = permission.split(".", 1)[0]
        return f"{resource}.*" in granted

    def _invalidate_rbac_cache(self) -> None:
        object.__setattr__(self, "_role_names_cache", None)
        object.__setattr__(self, "_permission_names_cache", None)

    def assign_role(self, role: str | Role) -> Role:
        role_obj = role if isinstance(role, Role) else get_or_create_role(role)
        existing = RoleUser.query().where("user_id", self.id).where("role_id", role_obj.id).first()
        if existing is None:
            RoleUser.create(user_id=self.id, role_id=role_obj.id)
        self._invalidate_rbac_cache()
        return role_obj

    def remove_role(self, role: str | Role) -> None:
        role_obj = role if isinstance(role, Role) else Role.query().where("name", role).first()
        if role_obj is not None:
            RoleUser.query().where("user_id", self.id).where("role_id", role_obj.id).delete()
        self._invalidate_rbac_cache()

    def to_public_dict(self) -> dict[str, Any]:
        verified = getattr(self, "email_verified_at", None) is not None
        return {
            "id": self.id,
            "name": getattr(self, "name", None),
            "email": getattr(self, "email", None),
            "roles": self.role_names(),
            "permissions": self.permission_names(),
            "email_verified": bool(verified),
        }


class User(AuthUserMixin, Model):
    table = "users"
    fillable = ["name", "email", "password_hash", "email_verified_at", "is_active"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=190)
    email = StringField(max_length=254, unique=True, index=True)
    password_hash = TextField()
    email_verified_at = DateTimeField(nullable=True)
    is_active = BooleanField(default=True)

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class Role(Model):
    table = "roles"
    fillable = ["name", "description"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=100, unique=True, index=True)
    description = StringField(max_length=255, nullable=True)

    def grant(self, permission: str | Permission) -> Permission:
        permission_obj = (
            permission
            if isinstance(permission, Permission)
            else get_or_create_permission(permission)
        )
        existing = (
            PermissionRole.query()
            .where("role_id", self.id)
            .where("permission_id", permission_obj.id)
            .first()
        )
        if existing is None:
            PermissionRole.create(role_id=self.id, permission_id=permission_obj.id)
        return permission_obj

    def permission_names(self) -> list[str]:
        names = []
        for grant in PermissionRole.query().where("role_id", self.id).get():
            permission = cast(Permission | None, Permission.find(grant.permission_id))
            if permission is not None:
                names.append(str(permission.name))
        return sorted(names)


class Permission(Model):
    table = "permissions"
    fillable = ["name", "description"]

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=150, unique=True, index=True)
    description = StringField(max_length=255, nullable=True)


class RoleUser(Model):
    table = "role_user"
    fillable = ["user_id", "role_id"]

    id = IntegerField(primary_key=True, auto_increment=True)
    user_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    role_id = IntegerField(index=True, references=("roles", "id"), on_delete="cascade")


class PermissionRole(Model):
    table = "permission_role"
    fillable = ["permission_id", "role_id"]

    id = IntegerField(primary_key=True, auto_increment=True)
    permission_id = IntegerField(index=True, references=("permissions", "id"), on_delete="cascade")
    role_id = IntegerField(index=True, references=("roles", "id"), on_delete="cascade")


class RefreshToken(Model):
    table = "refresh_tokens"
    fillable = [
        "user_id",
        "token_hash",
        "family_id",
        "expires_at",
        "revoked_at",
        "replaced_by_id",
    ]

    id = IntegerField(primary_key=True, auto_increment=True)
    user_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    token_hash = StringField(max_length=64, unique=True, index=True)
    family_id = StringField(max_length=64, index=True)
    expires_at = DateTimeField()
    revoked_at = DateTimeField(nullable=True)
    replaced_by_id = IntegerField(nullable=True)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and self.expires_at is not None and self.expires_at > _now()


class ApiToken(Model):
    table = "api_tokens"
    fillable = ["user_id", "name", "token_hash", "abilities", "last_used_at", "expires_at"]

    id = IntegerField(primary_key=True, auto_increment=True)
    user_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    name = StringField(max_length=150)
    token_hash = StringField(max_length=64, unique=True, index=True)
    abilities = JsonField(default=list)
    last_used_at = DateTimeField(nullable=True)
    expires_at = DateTimeField(nullable=True)

    def can(self, ability: str) -> bool:
        abilities = list(self.abilities or [])
        if ability in abilities or "*" in abilities:
            return True
        resource = ability.split(".", 1)[0]
        return f"{resource}.*" in abilities

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "abilities": list(self.abilities or []),
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": (
                created_at.isoformat()
                if (created_at := self._values.get("created_at")) is not None
                else None
            ),
        }


class ActionToken(Model):
    """Single-use signed-token record (password reset / email verify)."""

    table = "auth_action_tokens"
    fillable = ["user_id", "purpose", "token_hash", "expires_at", "used_at"]

    id = IntegerField(primary_key=True, auto_increment=True)
    user_id = IntegerField(index=True, references=("users", "id"), on_delete="cascade")
    purpose = StringField(max_length=50, index=True)
    token_hash = StringField(max_length=64, unique=True, index=True)
    expires_at = DateTimeField()
    used_at = DateTimeField(nullable=True)


AUTH_MODELS: tuple[type[Model], ...] = (
    User,
    Role,
    Permission,
    RoleUser,
    PermissionRole,
    RefreshToken,
    ApiToken,
    ActionToken,
)


def bind_database(db: Any) -> None:
    """Point every auth model at ``db`` (Database, Connection, or URL)."""
    if db is None:
        return
    if isinstance(db, str):
        from spanstack_database import Database

        db = Database(db)
    for model in AUTH_MODELS:
        model.set_database(db)


def create_auth_tables(db: Any = None) -> None:
    """Create auth tables if missing (idempotent).

    For managed schema changes use a migration calling this from
    ``up(schema)``-style code, or create the tables through your own
    migration; this helper is the zero-config path.
    """
    bind_database(db)
    for model in AUTH_MODELS:
        model.create_table()


# Migration helper alias (same operation, migration-flavoured name).
def auth_migration_up(db: Any = None) -> None:
    create_auth_tables(db)


def get_or_create_role(name: str, description: str | None = None) -> Role:
    role = cast(Role | None, Role.query().where("name", name).first())
    if role is None:
        role = cast(Role, Role.create(name=name, description=description))
    return role


def get_or_create_permission(name: str, description: str | None = None) -> Permission:
    permission = cast(Permission | None, Permission.query().where("name", name).first())
    if permission is None:
        permission = cast(Permission, Permission.create(name=name, description=description))
    return permission
