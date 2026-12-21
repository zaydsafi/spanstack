# Spanstack OAuth core: OAuth2 authorization-code flow with PKCE.
#
# Design notes:
# - Stdlib-only. All HTTP goes through an injectable ``transport`` callable
#   ``transport(HttpRequest) -> HttpResponse`` so tests (and apps with their
#   own HTTP client) never touch the network. ``UrllibTransport`` is the
#   default for real use.
# - This is an OAuth2 client, not a full OIDC validator: an ``id_token`` is
#   returned to the caller unverified. Identity comes from the provider's
#   userinfo endpoint over TLS. If you accept id_tokens directly, verify
#   their signature/iss/aud/exp with a proper OIDC library first, then use
#   ``verify_nonce`` on the validated claims.
# - State/nonce/code-verifier are generated with ``secrets`` and compared
#   with ``hmac.compare_digest``. Persist them server-side (session or
#   ``InMemoryStateStore`` for single-process apps) between redirect and
#   callback; never trust values that only round-tripped through the browser
#   without comparing them to a server-side copy.
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class OAuthError(Exception):
    """Base class for OAuth failures."""


class InvalidStateError(OAuthError):
    """Callback state does not match the state issued at redirect time."""


class InvalidNonceError(OAuthError):
    """Nonce in validated id_token claims does not match the issued nonce."""


class ProviderError(OAuthError):
    """The provider reported an error (callback param or token endpoint)."""

    def __init__(
        self,
        error: str,
        description: str | None = None,
        *,
        status: int | None = None,
    ) -> None:
        self.error = error
        self.description = description
        self.status = status
        message = error if not description else f"{error}: {description}"
        super().__init__(message)


class MissingEmailError(OAuthError):
    """Provider profile has no usable email and require_email is on."""


class TransportError(OAuthError):
    """The HTTP transport failed or returned an unusable response."""


# ---------------------------------------------------------------------------
# PKCE / state / nonce primitives
# ---------------------------------------------------------------------------


def generate_state() -> str:
    return secrets.token_urlsafe(32)


def generate_nonce() -> str:
    return secrets.token_urlsafe(32)


def generate_code_verifier() -> str:
    """RFC 7636 code verifier (43-128 chars, unreserved set)."""
    return secrets.token_urlsafe(64)  # 86 chars


def code_challenge_s256(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _constant_time_equal(expected: str | None, actual: str | None) -> bool:
    if not expected or not actual:
        return False
    return hmac.compare_digest(expected, actual)


def verify_state(expected: str | None, actual: str | None) -> None:
    if not _constant_time_equal(expected, actual):
        raise InvalidStateError("OAuth state mismatch (possible CSRF or expired login attempt)")


def verify_nonce(expected: str | None, claims_or_nonce: Mapping[str, Any] | str | None) -> None:
    """Check the nonce from *already signature-validated* id_token claims."""
    actual: Any = (
        claims_or_nonce.get("nonce") if isinstance(claims_or_nonce, Mapping) else claims_or_nonce
    )
    if not isinstance(actual, str) or not _constant_time_equal(expected, actual):
        raise InvalidNonceError("OAuth nonce mismatch")


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    # Form fields for POSTs (token exchange); None for GETs.
    form: dict[str, str] | None = None


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""

    def json(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.body)
        except (ValueError, TypeError) as exc:
            raise TransportError(f"provider returned non-JSON body (status {self.status})") from exc
        if not isinstance(parsed, dict):
            raise TransportError("provider returned JSON that is not an object")
        return parsed


Transport = Callable[[HttpRequest], HttpResponse]


class UrllibTransport:
    """Default transport built on urllib. Not used in tests."""

    def __init__(self, timeout: float = 10.0, user_agent: str = "spanstack-oauth") -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def __call__(self, request: HttpRequest) -> HttpResponse:
        data = None
        headers = {"User-Agent": self.user_agent, **request.headers}
        if request.form is not None:
            data = urllib.parse.urlencode(request.form).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        raw = urllib.request.Request(request.url, data=data, headers=headers, method=request.method)
        try:
            with urllib.request.urlopen(raw, timeout=self.timeout) as response:
                return HttpResponse(
                    status=response.status,
                    headers=dict(response.headers.items()),
                    body=response.read().decode("utf-8", errors="replace"),
                )
        except urllib.error.HTTPError as exc:  # provider error payloads live here
            return HttpResponse(
                status=exc.code,
                headers=dict(exc.headers.items()) if exc.headers else {},
                body=exc.read().decode("utf-8", errors="replace"),
            )
        except (urllib.error.URLError, OSError) as exc:
            raise TransportError(f"OAuth HTTP request failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Config / value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    client_id: str
    client_secret: str
    redirect_uri: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    scopes: tuple[str, ...] = ()
    # GitHub-style secondary endpoint listing the account's emails.
    emails_url: str | None = None
    extra_authorize_params: Mapping[str, str] = field(default_factory=dict)
    pkce: bool = True
    require_email: bool = True
    # Profile field overrides for non-standard providers.
    id_field: str | None = None
    email_field: str | None = None
    name_field: str | None = None
    avatar_field: str | None = None

    def __post_init__(self) -> None:
        for label, value in (
            ("name", self.name),
            ("client_id", self.client_id),
            ("redirect_uri", self.redirect_uri),
            ("authorize_url", self.authorize_url),
            ("token_url", self.token_url),
            ("userinfo_url", self.userinfo_url),
        ):
            if not value:
                raise ValueError(f"ProviderConfig.{label} is required")


@dataclass(frozen=True)
class AuthorizationRequest:
    """Everything to persist server-side before redirecting the browser."""

    url: str
    state: str
    nonce: str
    code_verifier: str | None = None
    code_challenge: str | None = None


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    token_type: str = "Bearer"
    refresh_token: str | None = None
    id_token: str | None = None  # unverified; see module notes
    expires_in: int | None = None
    scope: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class SocialUser:
    provider: str
    provider_id: str
    email: str | None = None
    name: str | None = None
    avatar_url: str | None = None
    email_verified: bool | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @property
    def id(self) -> str:
        return self.provider_id

    @property
    def avatar(self) -> str | None:
        return self.avatar_url

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "provider_id": self.provider_id,
            "email": self.email,
            "name": self.name,
            "avatar_url": self.avatar_url,
            "email_verified": self.email_verified,
        }


# ---------------------------------------------------------------------------
# Pending-authorization state store (single-process convenience)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PendingAuthorization:
    state: str
    nonce: str
    code_verifier: str | None
    provider: str
    expires_at: float


@runtime_checkable
class StateStore(Protocol):
    def save(self, pending: PendingAuthorization) -> None: ...

    def consume(self, state: str) -> PendingAuthorization | None:
        """Return and delete the pending record (one-time use)."""
        ...


class InMemoryStateStore:
    """Thread-safe TTL store for state/nonce/verifier.

    Single-process only: multi-worker deployments should keep the pending
    authorization in the user's server-side session instead.
    """

    def __init__(self, ttl: float = 600.0, clock: Callable[[], float] = time.time) -> None:
        self.ttl = ttl
        self.clock = clock
        self._items: dict[str, PendingAuthorization] = {}
        self._lock = threading.Lock()

    def save(self, pending: PendingAuthorization) -> None:
        with self._lock:
            self._purge()
            self._items[pending.state] = pending

    def consume(self, state: str) -> PendingAuthorization | None:
        with self._lock:
            self._purge()
            return self._items.pop(state, None)

    def _purge(self) -> None:
        now = self.clock()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            del self._items[key]


# ---------------------------------------------------------------------------
# Provider client
# ---------------------------------------------------------------------------


class OAuthProvider:
    def __init__(self, config: ProviderConfig, transport: Transport | None = None) -> None:
        self.config = config
        self.transport: Transport = transport or UrllibTransport()

    @property
    def name(self) -> str:
        return self.config.name

    # -- step 1: authorize URL ---------------------------------------------
    def authorize_url(
        self,
        *,
        state: str,
        nonce: str | None = None,
        code_challenge: str | None = None,
        extra_params: Mapping[str, str] | None = None,
    ) -> str:
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "state": state,
        }
        if self.config.scopes:
            params["scope"] = " ".join(self.config.scopes)
        if nonce:
            params["nonce"] = nonce
        if code_challenge:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = "S256"
        params.update(self.config.extra_authorize_params)
        if extra_params:
            params.update(extra_params)
        separator = "&" if "?" in self.config.authorize_url else "?"
        return f"{self.config.authorize_url}{separator}{urllib.parse.urlencode(params)}"

    def begin_authorization(
        self,
        *,
        store: StateStore | None = None,
        ttl: float = 600.0,
        clock: Callable[[], float] = time.time,
        extra_params: Mapping[str, str] | None = None,
    ) -> AuthorizationRequest:
        """Generate state/nonce/PKCE and build the redirect URL.

        Persist the returned values server-side (or pass ``store=``);
        they are required to validate the callback.
        """
        state = generate_state()
        nonce = generate_nonce()
        verifier = generate_code_verifier() if self.config.pkce else None
        challenge = code_challenge_s256(verifier) if verifier else None
        request = AuthorizationRequest(
            url=self.authorize_url(
                state=state, nonce=nonce, code_challenge=challenge, extra_params=extra_params
            ),
            state=state,
            nonce=nonce,
            code_verifier=verifier,
            code_challenge=challenge,
        )
        if store is not None:
            store.save(
                PendingAuthorization(
                    state=state,
                    nonce=nonce,
                    code_verifier=verifier,
                    provider=self.config.name,
                    expires_at=clock() + ttl,
                )
            )
        return request

    # -- step 2: callback validation ----------------------------------------
    def handle_callback(self, params: Mapping[str, str], *, expected_state: str | None) -> str:
        """Validate callback query params; return the authorization code."""
        error = params.get("error")
        if error:
            raise ProviderError(error, params.get("error_description"))
        verify_state(expected_state, params.get("state"))
        code = params.get("code")
        if not code:
            raise ProviderError("missing_code", "callback did not include an authorization code")
        return code

    # -- step 3: token exchange ---------------------------------------------
    def exchange_code(self, code: str, *, code_verifier: str | None = None) -> TokenSet:
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri,
            "client_id": self.config.client_id,
        }
        if self.config.client_secret:
            form["client_secret"] = self.config.client_secret
        if code_verifier:
            form["code_verifier"] = code_verifier
        elif self.config.pkce:
            raise OAuthError("PKCE is enabled but no code_verifier was supplied")
        return self._token_request(form)

    def refresh(self, refresh_token: str) -> TokenSet:
        form = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.config.client_id,
        }
        if self.config.client_secret:
            form["client_secret"] = self.config.client_secret
        return self._token_request(form)

    def _token_request(self, form: dict[str, str]) -> TokenSet:
        response = self.transport(
            HttpRequest(
                method="POST",
                url=self.config.token_url,
                headers={"Accept": "application/json"},
                form=form,
            )
        )
        payload = _parse_token_body(response)
        if response.status >= 400 or "error" in payload:
            raise ProviderError(
                str(payload.get("error") or "token_exchange_failed"),
                _optional_str(payload.get("error_description")),
                status=response.status,
            )
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise ProviderError(
                "missing_access_token",
                "token response did not include an access_token",
                status=response.status,
            )
        expires = payload.get("expires_in")
        return TokenSet(
            access_token=access_token,
            token_type=str(payload.get("token_type") or "Bearer"),
            refresh_token=_optional_str(payload.get("refresh_token")),
            id_token=_optional_str(payload.get("id_token")),
            expires_in=int(expires)
            if isinstance(expires, (int, float, str)) and str(expires).isdigit()
            else None,
            scope=_optional_str(payload.get("scope")),
            raw=dict(payload),
        )

    # -- step 4: userinfo -----------------------------------------------------
    def fetch_userinfo(self, access_token: str) -> SocialUser:
        payload = self._get_json(self.config.userinfo_url, access_token)
        user = self._map_profile(payload)
        if user.email is None and self.config.emails_url:
            email, verified = self._fetch_primary_email(access_token)
            if email:
                user = SocialUser(
                    provider=user.provider,
                    provider_id=user.provider_id,
                    email=email,
                    name=user.name,
                    avatar_url=user.avatar_url,
                    email_verified=verified,
                    raw=user.raw,
                )
        if self.config.require_email and not user.email:
            raise MissingEmailError(
                f"{self.config.name} profile has no email address; "
                "ask the user for one or set require_email=False"
            )
        return user

    def _get_json(self, url: str, access_token: str) -> dict[str, Any]:
        response = self.transport(
            HttpRequest(
                method="GET",
                url=url,
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {access_token}",
                },
            )
        )
        if response.status >= 400:
            payload: dict[str, Any] = {}
            with contextlib.suppress(TransportError):
                payload = response.json()
            raise ProviderError(
                str(payload.get("error") or "userinfo_failed"),
                _optional_str(payload.get("error_description") or payload.get("message")),
                status=response.status,
            )
        return response.json()

    def _fetch_primary_email(self, access_token: str) -> tuple[str | None, bool | None]:
        """GitHub shape: [{email, primary, verified, visibility}, ...]."""
        response = self.transport(
            HttpRequest(
                method="GET",
                url=str(self.config.emails_url),
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {access_token}",
                },
            )
        )
        if response.status >= 400:
            return None, None
        try:
            entries = json.loads(response.body)
        except ValueError:
            return None, None
        if not isinstance(entries, list):
            return None, None
        candidates = [e for e in entries if isinstance(e, dict) and e.get("email")]
        candidates.sort(
            key=lambda e: (bool(e.get("primary")), bool(e.get("verified"))), reverse=True
        )
        if not candidates:
            return None, None
        best = candidates[0]
        return str(best["email"]), bool(best["verified"]) if "verified" in best else None

    def _map_profile(self, payload: Mapping[str, Any]) -> SocialUser:
        cfg = self.config
        provider_id = _first(payload, cfg.id_field, "sub", "id")
        if provider_id is None or str(provider_id) == "":
            raise ProviderError("missing_provider_id", "userinfo response has no subject/id")
        verified = payload.get("email_verified")
        return SocialUser(
            provider=cfg.name,
            provider_id=str(provider_id),
            email=_optional_str(_first(payload, cfg.email_field, "email")),
            name=_optional_str(_first(payload, cfg.name_field, "name", "login")),
            avatar_url=_optional_str(
                _first(payload, cfg.avatar_field, "picture", "avatar_url", "avatar")
            ),
            email_verified=verified if isinstance(verified, bool) else None,
            raw=dict(payload),
        )

    # -- convenience: whole callback -----------------------------------------
    def authenticate(
        self,
        params: Mapping[str, str],
        *,
        expected_state: str | None,
        code_verifier: str | None = None,
    ) -> tuple[SocialUser, TokenSet]:
        code = self.handle_callback(params, expected_state=expected_state)
        tokens = self.exchange_code(code, code_verifier=code_verifier)
        user = self.fetch_userinfo(tokens.access_token)
        return user, tokens

    def authenticate_with_store(
        self, params: Mapping[str, str], *, store: StateStore
    ) -> tuple[SocialUser, TokenSet, PendingAuthorization]:
        """Callback flow where state/nonce/verifier live in a StateStore."""
        error = params.get("error")
        if error:
            raise ProviderError(error, params.get("error_description"))
        state = params.get("state")
        pending = store.consume(state) if state else None
        if pending is None or pending.provider != self.config.name:
            raise InvalidStateError("OAuth state unknown, expired, or already used")
        verify_state(pending.state, state)
        code = params.get("code")
        if not code:
            raise ProviderError("missing_code", "callback did not include an authorization code")
        tokens = self.exchange_code(code, code_verifier=pending.code_verifier)
        user = self.fetch_userinfo(tokens.access_token)
        return user, tokens, pending


def _first(payload: Mapping[str, Any], *fields: str | None) -> Any:
    for name in fields:
        if name and payload.get(name) not in (None, ""):
            return payload[name]
    return None


def _optional_str(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _parse_token_body(response: HttpResponse) -> dict[str, Any]:
    """Token endpoints answer JSON; GitHub historically answered form data."""
    body = response.body.strip()
    if not body:
        raise TransportError(f"empty token response (status {response.status})")
    if body.startswith("{"):
        return response.json()
    parsed = dict(urllib.parse.parse_qsl(body))
    if not parsed:
        raise TransportError(f"unparsable token response (status {response.status})")
    return dict(parsed)


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------


def google_provider(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    *,
    scopes: tuple[str, ...] = ("openid", "email", "profile"),
    transport: Transport | None = None,
    require_email: bool = True,
) -> OAuthProvider:
    return OAuthProvider(
        ProviderConfig(
            name="google",
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",
            userinfo_url="https://openidconnect.googleapis.com/v1/userinfo",
            scopes=scopes,
            require_email=require_email,
        ),
        transport=transport,
    )


def github_provider(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    *,
    scopes: tuple[str, ...] = ("read:user", "user:email"),
    transport: Transport | None = None,
    require_email: bool = True,
) -> OAuthProvider:
    return OAuthProvider(
        ProviderConfig(
            name="github",
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            authorize_url="https://github.com/login/oauth/authorize",
            token_url="https://github.com/login/oauth/access_token",
            userinfo_url="https://api.github.com/user",
            emails_url="https://api.github.com/user/emails",
            scopes=scopes,
            require_email=require_email,
        ),
        transport=transport,
    )
