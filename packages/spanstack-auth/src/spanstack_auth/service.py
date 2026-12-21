# Auth service + route mounting.
#
# Envelope (shared with the JS SDK contract):
#   success: {"success": true, "data": {...}}
#   error:   {"success": false, "error": {"status": N, "message": "..."}}
#   validation errors add "errors": {"field": ["message", ...]}
#
# Session-cookie login: POST /login (or /register) with
# {"session": true} additionally sets a signed, httpOnly session
# cookie (Secure unless config.cookie_secure is False; default Secure
# in production, relaxed in development/testing for http://localhost).
# GET /me accepts that cookie, a Bearer access JWT, or a Bearer nx_
# API token. Config session_login=True makes every login set it.
#
# Login rate limiting: a built-in per-(email, client) attempt counter
# (config.login_rate_limit / login_rate_window) returns 429. For
# multi-process deployments also add spanstack_http.RateLimitMiddleware
# in front of the app — the counter here is per-process.
from __future__ import annotations

import os
import secrets
import time
import uuid
import warnings
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from spanstack_http import JSONResponse, Request
from spanstack_http.sessions import load_session, sign_session
from spanstack_validation import Boolean, Email, List, Schema, String, ValidationError

from spanstack_auth.mailer import BaseMailer, ConsoleMailer, Mailer
from spanstack_auth.models import (
    ActionToken,
    ApiToken,
    RefreshToken,
    User,
    bind_database,
    create_auth_tables,
)
from spanstack_auth.passwords import hash_password, needs_rehash, verify_password
from spanstack_auth.tokens import (
    TokenError,
    decode_jwt,
    encode_jwt,
    generate_opaque_token,
    hash_token,
)

API_TOKEN_PREFIX = "nx_"


class AuthError(Exception):
    def __init__(self, status: int, message: str, errors: dict[str, list[str]] | None = None):
        self.status = status
        self.message = message
        self.errors = errors
        super().__init__(message)


class AuthConfigError(RuntimeError):
    pass


@dataclass
class AuthConfig:
    secret: str | None = None
    env: str = "production"
    access_token_ttl: int = 3600
    refresh_token_ttl: int = 30 * 24 * 3600
    reset_token_ttl: int = 3600
    verification_token_ttl: int = 24 * 3600
    min_password_length: int = 8
    default_roles: tuple[str, ...] = ()
    require_email_verified: bool = False
    send_verification_email: bool = True
    session_login: bool = False
    session_cookie_name: str = "spanstack_auth_session"
    session_max_age: int = 14 * 24 * 3600
    cookie_secure: bool | None = None  # None: Secure in production only
    cookie_samesite: str = "lax"
    login_rate_limit: int = 10
    login_rate_window: float = 60.0
    mailer: Mailer | BaseMailer | None = None
    _resolved_secret: str = field(default="", repr=False)

    def resolve_secret(self) -> str:
        if self._resolved_secret:
            return self._resolved_secret
        secret = self.secret or os.environ.get("SPANSTACK_AUTH_SECRET")
        if not secret:
            if self.env == "production":
                raise AuthConfigError(
                    "SPANSTACK_AUTH_SECRET is required in production "
                    "(pass secret= to mount_auth or set the environment variable)"
                )
            secret = secrets.token_hex(32)
            warnings.warn(
                "spanstack-auth: no SPANSTACK_AUTH_SECRET set; using an ephemeral "
                "development secret (tokens will not survive a restart)",
                stacklevel=3,
            )
        self._resolved_secret = secret
        return secret

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.env == "production"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def success(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"success": True, "data": data}, status_code=status)


def failure(error: AuthError) -> JSONResponse:
    body: dict[str, Any] = {
        "success": False,
        "error": {"status": error.status, "message": error.message},
    }
    if error.errors:
        body["errors"] = error.errors
    headers = {"www-authenticate": "Bearer"} if error.status == 401 else None
    return JSONResponse(body, status_code=error.status, headers=headers)


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(24))
    return _DUMMY_HASH


class AuthService:
    def __init__(self, config: AuthConfig | None = None, db: Any = None) -> None:
        self.config = config or AuthConfig()
        self.secret = self.config.resolve_secret()
        self.mailer: Any = self.config.mailer or ConsoleMailer()
        if db is not None:
            bind_database(db)
        self._login_attempts: dict[str, deque[float]] = {}

    # -- schema helpers ----------------------------------------------------
    def _register_schema(self) -> Schema:
        return Schema(
            {
                "name": String(required=True, min_length=1, max_length=190),
                "email": Email(required=True),
                "password": String(
                    required=True, min_length=self.config.min_password_length, strip=False
                ),
                "session": Boolean(required=False),
            }
        )

    def _login_schema(self) -> Schema:
        return Schema(
            {
                "email": Email(required=True),
                "password": String(required=True, strip=False),
                "session": Boolean(required=False),
            }
        )

    def _password_schema(self) -> Schema:
        return Schema(
            {
                "token": String(required=True),
                "password": String(
                    required=True, min_length=self.config.min_password_length, strip=False
                ),
            }
        )

    # -- tokens --------------------------------------------------------------
    def issue_access_token(self, user: User) -> str:
        return encode_jwt(
            {
                "sub": str(user.id),
                "email": user.email,
                "roles": user.role_names(),
                "type": "access",
            },
            self.secret,
            expires_in=self.config.access_token_ttl,
        )

    def issue_refresh_token(self, user: User, family_id: str | None = None) -> str:
        raw = generate_opaque_token()
        RefreshToken.create(
            user_id=user.id,
            token_hash=hash_token(raw),
            family_id=family_id or uuid.uuid4().hex,
            expires_at=_now() + timedelta(seconds=self.config.refresh_token_ttl),
        )
        return raw

    def token_payload(self, user: User, refresh_token: str | None = None) -> dict[str, Any]:
        return {
            "user": user.to_public_dict(),
            "access_token": self.issue_access_token(user),
            "refresh_token": refresh_token or self.issue_refresh_token(user),
            "token_type": "bearer",
            "expires_in": int(self.config.access_token_ttl),
        }

    def revoke_refresh_tokens(self, user_id: Any) -> None:
        RefreshToken.query().where("user_id", user_id).where_null("revoked_at").update(
            {"revoked_at": _now()}
        )

    # -- user operations -----------------------------------------------------
    def register_user(self, name: str, email: str, password: str) -> User:
        email = email.strip().lower()
        if User.query().where("email", email).first() is not None:
            raise AuthError(
                422, "Validation failed", {"email": ["This email is already registered."]}
            )
        user = cast(
            User,
            User.create(name=name.strip(), email=email, password_hash=hash_password(password)),
        )
        for role in self.config.default_roles:
            user.assign_role(role)
        if self.config.send_verification_email:
            self.send_verification(user)
        return user

    def authenticate(self, email: str, password: str) -> User:
        user = User.query().where("email", email.strip().lower()).first()
        # Verify against a dummy hash for unknown emails so response
        # timing does not reveal whether the account exists.
        encoded = user.password_hash if user is not None else _dummy_hash()
        ok = verify_password(password, encoded)
        if user is None or not ok or not user.is_active:
            raise AuthError(401, "Invalid email or password")
        if self.config.require_email_verified and not user.email_verified:
            raise AuthError(403, "Email address is not verified")
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
            user.save()
        return user

    def _check_login_rate(self, request: Request, email: str) -> None:
        limit = self.config.login_rate_limit
        if limit <= 0:
            return
        client = request.client[0] if request.client else "unknown"
        key = f"{client}:{email.strip().lower()}"
        now = time.monotonic()
        attempts = self._login_attempts.setdefault(key, deque())
        while attempts and attempts[0] <= now - self.config.login_rate_window:
            attempts.popleft()
        if len(attempts) >= limit:
            raise AuthError(429, "Too many login attempts; try again later")
        attempts.append(now)

    # -- action tokens (reset / verification) --------------------------------
    def _issue_action_token(self, user: User, purpose: str, ttl: int) -> str:
        raw = encode_jwt(
            {"sub": str(user.id), "type": purpose},
            self.secret,
            expires_in=ttl,
        )
        ActionToken.create(
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_token(raw),
            expires_at=_now() + timedelta(seconds=ttl),
        )
        return raw

    def _consume_action_token(self, raw: str, purpose: str) -> User:
        try:
            claims = decode_jwt(raw, self.secret)
        except TokenError as exc:
            raise AuthError(400, "Invalid or expired token") from exc
        if claims.get("type") != purpose:
            raise AuthError(400, "Invalid or expired token")
        record = (
            ActionToken.query()
            .where("token_hash", hash_token(raw))
            .where("purpose", purpose)
            .first()
        )
        if record is None or record.used_at is not None or record.expires_at <= _now():
            raise AuthError(400, "Invalid or expired token")
        record.used_at = _now()
        record.save()
        user = cast(User | None, User.find(record.user_id))
        if user is None:
            raise AuthError(400, "Invalid or expired token")
        return user

    def send_password_reset(self, user: User) -> None:
        token = self._issue_action_token(user, "password_reset", self.config.reset_token_ttl)
        self.mailer.send_password_reset(user, token)

    def send_verification(self, user: User) -> None:
        token = self._issue_action_token(
            user, "email_verification", self.config.verification_token_ttl
        )
        self.mailer.send_email_verification(user, token)

    # -- request authentication ------------------------------------------------
    def user_from_bearer(self, token: str) -> tuple[User, dict[str, Any]] | None:
        """Resolve a Bearer token (JWT access or nx_ API token)."""
        if token.startswith(API_TOKEN_PREFIX):
            record = ApiToken.query().where("token_hash", hash_token(token)).first()
            if record is None:
                return None
            if record.expires_at is not None and record.expires_at <= _now():
                return None
            user = cast(User | None, User.find(record.user_id))
            if user is None or not user.is_active:
                return None
            record.last_used_at = _now()
            record.save()
            return user, {
                "auth_type": "api_token",
                "abilities": list(record.abilities or []),
                "api_token_id": record.id,
            }
        try:
            claims = decode_jwt(token, self.secret)
        except TokenError:
            return None
        if claims.get("type") != "access":
            return None
        user = cast(User | None, User.find(claims.get("sub")))
        if user is None or not user.is_active:
            return None
        return user, {"auth_type": "jwt", "abilities": None, "claims": claims}

    def user_from_session_cookie(self, request: Request) -> User | None:
        raw = request.cookies.get(self.config.session_cookie_name)
        data = load_session(raw, self.secret) if raw else None
        if not data or data.get("user_id") is None:
            return None
        user = cast(User | None, User.find(data["user_id"]))
        if user is None or not user.is_active:
            return None
        return user

    def authenticate_request(self, request: Request) -> User | None:
        """Bearer (JWT/API token) first, then the session cookie.

        Sets request.state["user"], ["auth_type"], ["abilities"].
        """
        header = request.headers.get("authorization", "") or ""
        if header.lower().startswith("bearer "):
            resolved = self.user_from_bearer(header[7:].strip())
            if resolved is not None:
                user, info = resolved
                request.state["user"] = user
                request.state["auth_type"] = info["auth_type"]
                request.state["abilities"] = info.get("abilities")
                request.state["auth_service"] = self
                return user
            return None
        session_user = self.user_from_session_cookie(request)
        if session_user is not None:
            request.state["user"] = session_user
            request.state["auth_type"] = "session"
            request.state["abilities"] = None
            request.state["auth_service"] = self
        return session_user

    def require_user(self, request: Request) -> User:
        user = request.state.get("user") or self.authenticate_request(request)
        if user is None:
            raise AuthError(401, "Unauthenticated")
        return user

    # -- route middleware factories (see guards.py) ---------------------------
    def require_auth(self):  # type: ignore[no-untyped-def]
        from spanstack_auth.guards import auth_middleware

        return auth_middleware(self)

    def requires_permission(self, permission: str):  # type: ignore[no-untyped-def]
        from spanstack_auth.guards import permission_middleware

        return permission_middleware(self, permission)

    def requires_role(self, role: str):  # type: ignore[no-untyped-def]
        from spanstack_auth.guards import role_middleware

        return role_middleware(self, role)

    # -- handlers ---------------------------------------------------------------
    async def _body(self, request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _validated(self, schema: Schema, data: dict[str, Any]) -> dict[str, Any]:
        try:
            return schema.validate(data)
        except ValidationError as exc:
            raise AuthError(422, "Validation failed", exc.errors) from exc

    def _maybe_session_cookie(
        self, response: JSONResponse, user: User, data: dict[str, Any]
    ) -> JSONResponse:
        if data.get("session") or self.config.session_login:
            token = sign_session(
                {"user_id": user.id}, self.secret, max_age=self.config.session_max_age
            )
            response.set_cookie(
                self.config.session_cookie_name,
                token,
                max_age=self.config.session_max_age,
                httponly=True,
                secure=self.config.secure_cookies,
                samesite=self.config.cookie_samesite,
            )
        return response

    async def handle_register(self, request: Request) -> JSONResponse:
        try:
            data = self._validated(self._register_schema(), await self._body(request))
            user = self.register_user(data["name"], data["email"], data["password"])
            response = success(self.token_payload(user), status=201)
            return self._maybe_session_cookie(response, user, data)
        except AuthError as exc:
            return failure(exc)

    async def handle_login(self, request: Request) -> JSONResponse:
        try:
            data = self._validated(self._login_schema(), await self._body(request))
            self._check_login_rate(request, data["email"])
            user = self.authenticate(data["email"], data["password"])
            response = success(self.token_payload(user))
            return self._maybe_session_cookie(response, user, data)
        except AuthError as exc:
            return failure(exc)

    async def handle_refresh(self, request: Request) -> JSONResponse:
        try:
            data = await self._body(request)
            raw = str(data.get("refresh_token") or "")
            if not raw:
                raise AuthError(
                    422, "Validation failed", {"refresh_token": ["This field is required."]}
                )
            record = RefreshToken.query().where("token_hash", hash_token(raw)).first()
            if record is None:
                raise AuthError(401, "Invalid refresh token")
            if record.revoked_at is not None:
                # Reuse of a rotated/revoked token: treat as theft and
                # revoke every refresh token the user holds.
                self.revoke_refresh_tokens(record.user_id)
                raise AuthError(401, "Refresh token reuse detected; all sessions revoked")
            if record.expires_at <= _now():
                raise AuthError(401, "Refresh token has expired")
            user = cast(User | None, User.find(record.user_id))
            if user is None or not user.is_active:
                raise AuthError(401, "Invalid refresh token")
            new_raw = self.issue_refresh_token(user, family_id=record.family_id)
            new_record = RefreshToken.query().where("token_hash", hash_token(new_raw)).first()
            record.revoked_at = _now()
            record.replaced_by_id = new_record.id if new_record else None
            record.save()
            payload = self.token_payload(user, refresh_token=new_raw)
            return success(
                {
                    "access_token": payload["access_token"],
                    "refresh_token": new_raw,
                    "token_type": "bearer",
                    "expires_in": payload["expires_in"],
                }
            )
        except AuthError as exc:
            return failure(exc)

    async def handle_logout(self, request: Request) -> JSONResponse:
        data = await self._body(request)
        raw = str(data.get("refresh_token") or "")
        if raw:
            record = RefreshToken.query().where("token_hash", hash_token(raw)).first()
            if record is not None and record.revoked_at is None:
                record.revoked_at = _now()
                record.save()
        else:
            # Bearer/session logout revokes all of the user's refresh
            # tokens (the access JWT itself is short-lived/stateless).
            user = self.authenticate_request(request)
            if user is not None:
                self.revoke_refresh_tokens(user.id)
        response = success({"logged_out": True})
        response.delete_cookie(self.config.session_cookie_name)
        return response

    async def handle_me(self, request: Request) -> JSONResponse:
        try:
            user = self.require_user(request)
            return success({"user": user.to_public_dict()})
        except AuthError as exc:
            return failure(exc)

    async def handle_forgot_password(self, request: Request) -> JSONResponse:
        data = await self._body(request)
        email = str(data.get("email") or "").strip().lower()
        user = User.query().where("email", email).first() if email else None
        if user is not None and user.is_active:
            self.send_password_reset(user)
        # Always 200: never reveal whether the email is registered.
        return success(
            {"message": "If that email is registered, a password reset link has been sent."}
        )

    async def handle_reset_password(self, request: Request) -> JSONResponse:
        try:
            data = self._validated(self._password_schema(), await self._body(request))
            user = self._consume_action_token(data["token"], "password_reset")
            user.password_hash = hash_password(data["password"])
            user.save()
            self.revoke_refresh_tokens(user.id)
            return success({"message": "Password has been reset."})
        except AuthError as exc:
            return failure(exc)

    async def handle_verify_email(self, request: Request, token: str | None = None) -> JSONResponse:
        try:
            raw = token or str((await self._body(request)).get("token") or "")
            if not raw:
                raise AuthError(422, "Validation failed", {"token": ["This field is required."]})
            user = self._consume_action_token(raw, "email_verification")
            if user.email_verified_at is None:
                user.email_verified_at = _now()
                user.save()
            return success({"message": "Email address verified.", "user": user.to_public_dict()})
        except AuthError as exc:
            return failure(exc)

    async def handle_resend_verification(self, request: Request) -> JSONResponse:
        try:
            user = self.require_user(request)
            if not user.email_verified:
                self.send_verification(user)
            return success({"message": "Verification email sent."})
        except AuthError as exc:
            return failure(exc)

    # -- API tokens ---------------------------------------------------------------
    async def handle_create_api_token(self, request: Request) -> JSONResponse:
        try:
            user = self.require_user(request)
            schema = Schema(
                {
                    "name": String(required=True, min_length=1, max_length=150),
                    "abilities": List(String(), required=False),
                }
            )
            data = self._validated(schema, await self._body(request))
            raw = generate_opaque_token(API_TOKEN_PREFIX, nbytes=32)
            record = cast(
                ApiToken,
                ApiToken.create(
                    user_id=user.id,
                    name=data["name"],
                    token_hash=hash_token(raw),
                    abilities=list(data.get("abilities") or ["*"]),
                ),
            )
            return success({"api_token": record.to_public_dict(), "token": raw}, status=201)
        except AuthError as exc:
            return failure(exc)

    async def handle_list_api_tokens(self, request: Request) -> JSONResponse:
        try:
            user = self.require_user(request)
            records = ApiToken.query().where("user_id", user.id).order_by("id").get()
            return success({"api_tokens": [r.to_public_dict() for r in records]})
        except AuthError as exc:
            return failure(exc)

    async def handle_revoke_api_token(
        self,
        request: Request,
        id: int,  # noqa: A002 - path param name
    ) -> JSONResponse:
        try:
            user = self.require_user(request)
            record = ApiToken.query().where("id", id).where("user_id", user.id).first()
            if record is None:
                raise AuthError(404, "API token not found")
            record.delete()
            return success({"deleted": True, "revoked": True})
        except AuthError as exc:
            return failure(exc)


def mount_auth(
    app: Any,
    db: Any = None,
    *,
    prefix: str = "/api/auth",
    config: AuthConfig | None = None,
    create_tables: bool = True,
    **config_kwargs: Any,
) -> AuthService:
    """Mount auth endpoints on ``app`` and return the AuthService.

        db = Database("sqlite:///app.sqlite3")
        auth = mount_auth(app, db)   # secret from SPANSTACK_AUTH_SECRET

        @app.get("/posts", middleware=[auth.require_auth()])
        async def posts(request): ...

    ``db`` may be a Database, a Connection, a database URL, or None
    (models then use the ORM default database). Extra keyword
    arguments are AuthConfig fields (secret=, mailer=, env=, ...);
    ``env`` defaults to the application's environment.
    """
    if config is None:
        config_kwargs.setdefault("env", getattr(app, "env", "production"))
        config = AuthConfig(**config_kwargs)
    elif config_kwargs:
        raise TypeError("Pass either config= or AuthConfig keyword arguments, not both")
    service = AuthService(config, db=db)
    if create_tables:
        create_auth_tables()
    prefix = "/" + prefix.strip("/")
    group = app.group(prefix, name_prefix="auth.")

    register_schema = service._register_schema()
    login_schema = service._login_schema()
    group.add_route(
        "/register",
        service.handle_register,
        methods=("POST",),
        name="register",
        schema=register_schema,
        summary="Register a new user",
        tags=["auth"],
    )
    group.add_route(
        "/login",
        service.handle_login,
        methods=("POST",),
        name="login",
        schema=login_schema,
        summary="Log in",
        tags=["auth"],
    )
    group.add_route(
        "/refresh",
        service.handle_refresh,
        methods=("POST",),
        name="refresh",
        summary="Rotate a refresh token",
        tags=["auth"],
    )
    group.add_route(
        "/logout",
        service.handle_logout,
        methods=("POST",),
        name="logout",
        summary="Log out (revokes refresh token)",
        tags=["auth"],
    )
    group.add_route(
        "/me",
        service.handle_me,
        methods=("GET", "HEAD"),
        name="me",
        summary="Current user",
        tags=["auth"],
        security=True,
    )
    group.add_route(
        "/forgot-password",
        service.handle_forgot_password,
        methods=("POST",),
        name="forgot-password",
        summary="Request a password reset",
        tags=["auth"],
    )
    group.add_route(
        "/reset-password",
        service.handle_reset_password,
        methods=("POST",),
        name="reset-password",
        summary="Reset password with token",
        tags=["auth"],
    )
    group.add_route(
        "/verify-email",
        service.handle_verify_email,
        methods=("POST",),
        name="verify-email",
        summary="Verify email with token",
        tags=["auth"],
    )

    async def verify_email_link(request: Request, token: str) -> JSONResponse:
        return await service.handle_verify_email(request, token)

    group.add_route(
        "/verify-email/{token}",
        verify_email_link,
        methods=("GET", "HEAD"),
        name="verify-email-link",
        summary="Verify email (link)",
        tags=["auth"],
    )
    group.add_route(
        "/resend-verification",
        service.handle_resend_verification,
        methods=("POST",),
        name="resend-verification",
        summary="Resend verification email",
        tags=["auth"],
        security=True,
    )
    group.add_route(
        "/api-tokens",
        service.handle_create_api_token,
        methods=("POST",),
        name="api-tokens.create",
        summary="Create an API token",
        tags=["auth"],
        security=True,
    )
    group.add_route(
        "/api-tokens",
        service.handle_list_api_tokens,
        methods=("GET", "HEAD"),
        name="api-tokens.list",
        summary="List API tokens",
        tags=["auth"],
        security=True,
    )
    group.add_route(
        "/api-tokens/{id:int}",
        service.handle_revoke_api_token,
        methods=("DELETE",),
        name="api-tokens.delete",
        summary="Revoke an API token",
        tags=["auth"],
        security=True,
    )
    group.add_route(
        "/api-tokens/{id:int}/revoke",
        service.handle_revoke_api_token,
        methods=("POST",),
        name="api-tokens.revoke",
        summary="Revoke an API token",
        tags=["auth"],
        security=True,
    )
    app.state["auth"] = service
    app.auth = service  # type: ignore[attr-defined]
    return service
