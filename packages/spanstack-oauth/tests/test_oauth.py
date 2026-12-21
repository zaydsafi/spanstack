# OAuth tests: recorded-shape Google/GitHub fixtures via fake transport.
# No network. All credentials below are fake test values.
import json
import urllib.parse

import pytest
from spanstack_oauth import (
    AccountLinkConflictError,
    AccountLinker,
    HttpResponse,
    InMemoryLinkStore,
    InMemoryStateStore,
    InvalidNonceError,
    InvalidStateError,
    MissingEmailError,
    OAuthError,
    OAuthProvider,
    ProviderConfig,
    ProviderError,
    SocialUser,
    code_challenge_s256,
    generate_code_verifier,
    github_provider,
    google_provider,
    link_or_create_user,
    verify_nonce,
    verify_state,
)

GOOGLE_TOKEN = {
    "access_token": "fake-google-access-token",
    "expires_in": 3599,
    "refresh_token": "fake-google-refresh-token",
    "scope": "openid https://www.googleapis.com/auth/userinfo.email",
    "token_type": "Bearer",
    "id_token": "fake.header.signature",
}
GOOGLE_USERINFO = {
    "sub": "110169484474386276334",
    "name": "Test User",
    "given_name": "Test",
    "picture": "https://lh3.googleusercontent.com/a/fake=s96-c",
    "email": "test.user@example.com",
    "email_verified": True,
}
GITHUB_USER = {
    "login": "testuser",
    "id": 583231,
    "avatar_url": "https://avatars.githubusercontent.com/u/583231?v=4",
    "name": "Test User",
    "email": None,  # private email: must fall back to /user/emails
}
GITHUB_EMAILS = [
    {"email": "secondary@example.com", "primary": False, "verified": True, "visibility": None},
    {"email": "primary@example.com", "primary": True, "verified": True, "visibility": "private"},
]


class FakeTransport:
    """Routes by URL suffix; records every request."""

    def __init__(self, routes):
        self.routes = routes  # list of (url_suffix, HttpResponse)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        for suffix, response in self.routes:
            if request.url.endswith(suffix):
                return response
        raise AssertionError(f"unexpected request: {request.method} {request.url}")


def json_response(payload, status=200):
    return HttpResponse(
        status=status, headers={"Content-Type": "application/json"}, body=json.dumps(payload)
    )


def google(transport, **kwargs):
    return google_provider(
        "fake-client-id",
        "fake-client-secret",
        "https://app.example.com/auth/google/callback",
        transport=transport,
        **kwargs,
    )


def github(transport, **kwargs):
    return github_provider(
        "fake-client-id",
        "fake-client-secret",
        "https://app.example.com/auth/github/callback",
        transport=transport,
        **kwargs,
    )


def test_pkce_challenge_matches_rfc7636_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert code_challenge_s256(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    generated = generate_code_verifier()
    assert 43 <= len(generated) <= 128


def test_google_authorize_url_has_pkce_state_nonce_scopes():
    provider = google(FakeTransport([]))
    request = provider.begin_authorization()
    parsed = urllib.parse.urlparse(request.url)
    params = dict(urllib.parse.parse_qsl(parsed.query))
    assert parsed.netloc == "accounts.google.com"
    assert params["response_type"] == "code"
    assert params["client_id"] == "fake-client-id"
    assert params["redirect_uri"] == "https://app.example.com/auth/google/callback"
    assert params["scope"] == "openid email profile"
    assert params["state"] == request.state
    assert params["nonce"] == request.nonce
    assert params["code_challenge_method"] == "S256"
    assert params["code_challenge"] == code_challenge_s256(request.code_verifier)


def test_github_preset_endpoints_and_scopes():
    provider = github(FakeTransport([]))
    request = provider.begin_authorization()
    assert request.url.startswith("https://github.com/login/oauth/authorize?")
    params = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(request.url).query))
    assert params["scope"] == "read:user user:email"
    assert provider.config.token_url == "https://github.com/login/oauth/access_token"
    assert provider.config.emails_url == "https://api.github.com/user/emails"


def test_state_and_nonce_verification():
    verify_state("abc", "abc")
    with pytest.raises(InvalidStateError):
        verify_state("abc", "xyz")
    with pytest.raises(InvalidStateError):
        verify_state("abc", None)
    with pytest.raises(InvalidStateError):
        verify_state(None, "abc")
    verify_nonce("n1", {"nonce": "n1"})
    with pytest.raises(InvalidNonceError):
        verify_nonce("n1", {"nonce": "other"})


def test_google_full_flow_with_state_store():
    transport = FakeTransport(
        [
            ("/token", json_response(GOOGLE_TOKEN)),
            ("/v1/userinfo", json_response(GOOGLE_USERINFO)),
        ]
    )
    provider = google(transport)
    store = InMemoryStateStore()
    request = provider.begin_authorization(store=store)
    user, tokens, pending = provider.authenticate_with_store(
        {"code": "fake-auth-code", "state": request.state}, store=store
    )
    assert pending.nonce == request.nonce
    assert user.provider == "google"
    assert user.provider_id == GOOGLE_USERINFO["sub"]
    assert user.id == user.provider_id
    assert user.email == "test.user@example.com"
    assert user.name == "Test User"
    assert user.avatar_url.endswith("=s96-c")
    assert user.email_verified is True
    assert tokens.access_token == "fake-google-access-token"
    assert tokens.refresh_token == "fake-google-refresh-token"
    assert tokens.expires_in == 3599
    # Token exchange sent the PKCE verifier + form fields.
    token_request = transport.requests[0]
    assert token_request.method == "POST"
    assert token_request.form["grant_type"] == "authorization_code"
    assert token_request.form["code_verifier"] == request.code_verifier
    assert token_request.form["client_secret"] == "fake-client-secret"
    # Userinfo used the bearer token.
    assert transport.requests[1].headers["Authorization"] == "Bearer fake-google-access-token"
    # State is one-time use.
    with pytest.raises(InvalidStateError):
        provider.authenticate_with_store(
            {"code": "fake-auth-code", "state": request.state}, store=store
        )


def test_callback_provider_error_and_bad_state():
    provider = google(FakeTransport([]))
    with pytest.raises(ProviderError) as excinfo:
        provider.handle_callback(
            {"error": "access_denied", "error_description": "user refused"},
            expected_state="s",
        )
    assert excinfo.value.error == "access_denied"
    with pytest.raises(InvalidStateError):
        provider.handle_callback({"code": "c", "state": "wrong"}, expected_state="right")
    with pytest.raises(ProviderError):
        provider.handle_callback({"state": "right"}, expected_state="right")


def test_token_endpoint_error_json():
    transport = FakeTransport(
        [
            (
                "/token",
                json_response(
                    {"error": "invalid_grant", "error_description": "code expired"}, status=400
                ),
            ),
        ]
    )
    provider = google(transport)
    with pytest.raises(ProviderError) as excinfo:
        provider.exchange_code("stale-code", code_verifier="verifier")
    assert excinfo.value.error == "invalid_grant"
    assert excinfo.value.status == 400


def test_github_form_encoded_token_and_private_email_fallback():
    transport = FakeTransport(
        [
            (
                "/login/oauth/access_token",
                HttpResponse(
                    status=200,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    body="access_token=fake-github-token&scope=read%3Auser%2Cuser%3Aemail"
                    "&token_type=bearer",
                ),
            ),
            ("/user/emails", json_response(GITHUB_EMAILS)),
            ("/user", json_response(GITHUB_USER)),
        ]
    )
    provider = github(transport)
    request = provider.begin_authorization()
    user, tokens = provider.authenticate(
        {"code": "fake-code", "state": request.state},
        expected_state=request.state,
        code_verifier=request.code_verifier,
    )
    assert tokens.access_token == "fake-github-token"
    assert user.provider_id == "583231"  # numeric id stringified
    assert user.email == "primary@example.com"  # primary wins over secondary
    assert user.email_verified is True
    assert user.avatar == GITHUB_USER["avatar_url"]


def test_missing_email_raises_unless_opted_out():
    profile = {"sub": "123", "name": "No Email"}
    transport = FakeTransport([("/v1/userinfo", json_response(profile))])
    with pytest.raises(MissingEmailError):
        google(transport).fetch_userinfo("fake-token")
    transport2 = FakeTransport([("/v1/userinfo", json_response(profile))])
    user = google(transport2, require_email=False).fetch_userinfo("fake-token")
    assert user.email is None


def test_userinfo_http_error_and_missing_id():
    transport = FakeTransport(
        [
            ("/v1/userinfo", json_response({"error": "invalid_token"}, status=401)),
        ]
    )
    with pytest.raises(ProviderError) as excinfo:
        google(transport).fetch_userinfo("bad-token")
    assert excinfo.value.status == 401

    transport2 = FakeTransport([("/v1/userinfo", json_response({"email": "a@example.com"}))])
    with pytest.raises(ProviderError):
        google(transport2).fetch_userinfo("fake-token")


def test_generic_provider_custom_fields_and_no_pkce():
    config = ProviderConfig(
        name="custom",
        client_id="cid",
        client_secret="fake-secret",
        redirect_uri="https://app.example.com/cb",
        authorize_url="https://idp.example.com/authorize?prompt=consent",
        token_url="https://idp.example.com/token",
        userinfo_url="https://idp.example.com/me",
        scopes=("profile",),
        pkce=False,
        id_field="uid",
        avatar_field="photo",
    )
    transport = FakeTransport(
        [
            ("/token", json_response({"access_token": "tok", "token_type": "Bearer"})),
            (
                "/me",
                json_response(
                    {"uid": 7, "email": "c@example.com", "name": "C", "photo": "https://x/y.png"}
                ),
            ),
        ]
    )
    provider = OAuthProvider(config, transport=transport)
    request = provider.begin_authorization()
    assert request.code_verifier is None
    assert "prompt=consent&" in request.url
    assert "code_challenge" not in request.url
    user, _tokens = provider.authenticate(
        {"code": "c", "state": request.state}, expected_state=request.state
    )
    assert (user.provider_id, user.avatar_url) == ("7", "https://x/y.png")
    assert "code_verifier" not in transport.requests[0].form


def test_pkce_provider_requires_verifier_on_exchange():
    provider = google(FakeTransport([]))
    with pytest.raises(OAuthError):
        provider.exchange_code("code")  # no verifier


def test_refresh_token_grant():
    transport = FakeTransport(
        [
            ("/token", json_response({"access_token": "new-token", "expires_in": 3600})),
        ]
    )
    tokens = google(transport).refresh("fake-refresh")
    assert tokens.access_token == "new-token"
    assert transport.requests[0].form["grant_type"] == "refresh_token"


def test_state_store_expiry():
    now = [1000.0]
    store = InMemoryStateStore(ttl=60, clock=lambda: now[0])
    provider = google(FakeTransport([]))
    request = provider.begin_authorization(store=store, ttl=60, clock=lambda: now[0])
    now[0] += 61
    assert store.consume(request.state) is None


class FakeUser:
    def __init__(self, id, email):
        self.id = id
        self.email = email


def test_account_linking_create_then_reuse():
    store = InMemoryLinkStore()
    users = {}
    calls = []

    def find_or_create(social):
        calls.append(social.provider_id)
        if social.email not in users:
            users[social.email] = FakeUser(len(users) + 1, social.email)
        return users[social.email]

    linker = AccountLinker(store, find_or_create, get_user=lambda uid: FakeUser(uid, "x@y.z"))
    social = SocialUser(provider="google", provider_id="g-1", email="a@example.com")
    first = linker.resolve(social)
    assert first.created_link is True
    assert first.user_id == 1
    # Returning login, even with a changed provider email, reuses the link
    # and does not call find_or_create again.
    changed = SocialUser(provider="google", provider_id="g-1", email="new@example.com")
    second = linker.resolve(changed)
    assert second.created_link is False
    assert second.user_id == 1
    assert calls == ["g-1"]
    assert [link.provider for link in store.for_user(1)] == ["google"]
    assert linker.unlink("google", "g-1") is True
    assert linker.unlink("google", "g-1") is False


def test_account_link_conflict_and_link_existing():
    store = InMemoryLinkStore()
    social = SocialUser(provider="github", provider_id="gh-9", email="a@example.com")
    result = link_or_create_user(social, find_or_create=lambda s: FakeUser(1, s.email), store=store)
    assert result.created_link is True
    linker = AccountLinker(store, find_or_create=lambda s: FakeUser(2, s.email))
    with pytest.raises(AccountLinkConflictError):
        linker.link_existing(social, FakeUser(2, "b@example.com"))
    # Idempotent for the same user.
    same = linker.link_existing(social, FakeUser(1, "a@example.com"))
    assert same.user_id == 1


def test_find_or_create_returning_bare_id():
    store = InMemoryLinkStore()
    social = SocialUser(provider="google", provider_id="g-2", email="a@example.com")
    result = link_or_create_user(social, find_or_create=lambda s: 42, store=store)
    assert result.user_id == 42
    again = link_or_create_user(social, find_or_create=lambda s: 99, store=store)
    assert again.user_id == 42 and again.created_link is False
