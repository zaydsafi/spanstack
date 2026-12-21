# Enterprise SaaS example (Milestone 11): multi-tenancy isolation,
# mock SSO login, MFA (TOTP), API keys, audit hash chain, admin panel.
#
# Demo only: in-memory stores, a mock OIDC IdP generated in-process
# (no real identity provider, no real secrets), demo admin token.
from __future__ import annotations

from spanstack_core import Application
from spanstack_enterprise import (
    AdminField,
    AdminModel,
    AdminSite,
    APIKeyError,
    APIKeyManager,
    AuditLog,
    AuditMiddleware,
    OIDCConfig,
    TenantMiddleware,
    TenantScopedStore,
    TenantStore,
    authorization_url,
    current_tenant,
    generate_rsa_keypair,
    generate_totp_secret,
    jwk_from_public,
    pkce_pair,
    provisioning_uri,
    sign_rs256,
    totp_code,
    validate_id_token,
    verify_totp,
)
from spanstack_http import JSONResponse

# --- tenants + row-level scoped data -------------------------------------
tenants = TenantStore()
tenants.create("acme", "Acme Inc", quotas={"users": 50})
tenants.create("globex", "Globex GmbH", quotas={"users": 10})
notes = TenantScopedStore()
notes.insert("notes", {"title": "Acme roadmap"}, tenant="acme")
notes.insert("notes", {"title": "Globex launch"}, tenant="globex")

audit = AuditLog()
keys = APIKeyManager()
_demo_key, _demo_record = keys.create("demo-read", ["notes.read"], tenant="acme")

# --- mock OIDC IdP (test keypair generated in-process; NOT a real IdP) ---
_idp_key = generate_rsa_keypair(1024)
OIDC = OIDCConfig(
    issuer="https://idp.example.test",
    client_id="spanstack-demo",
    authorization_endpoint="https://idp.example.test/authorize",
    token_endpoint="https://idp.example.test/token",
    jwks_uri="https://idp.example.test/jwks",
    redirect_uri="http://localhost:8000/auth/callback",
)
JWKS = {"keys": [jwk_from_public(_idp_key.n, _idp_key.e, "demo-1")]}

_mfa_secret = generate_totp_secret()

app = Application("enterprise-saas", env="testing")
app.add_middleware(TenantMiddleware, store=tenants, strategies=("header",), required=False)
app.add_middleware(AuditMiddleware, log=audit)


@app.get("/health")
async def health():
    return {"status": "ok", "milestone": 11}


@app.get("/notes")
async def list_notes(request):
    tenant = current_tenant()
    if tenant is None:
        if request.headers.get("x-tenant"):
            return JSONResponse({"error": "unknown tenant"}, status_code=404)
        return JSONResponse({"error": "X-Tenant header required"}, status_code=400)
    rows = notes.list("notes", tenant=tenant.slug)
    return {"tenant": tenant.slug, "notes": [r["data"] for r in rows]}


@app.post("/notes")
async def create_note(request):
    tenant = current_tenant()
    if tenant is None:
        return JSONResponse({"error": "X-Tenant header required"}, status_code=400)
    body = await request.json()
    row = notes.insert("notes", {"title": str(body.get("title", ""))}, tenant=tenant.slug)
    audit.record("demo", "note.create", f"notes/{row['id']}", tenant=tenant.slug)
    return JSONResponse(row, status_code=201)


@app.get("/api/notes")
async def api_notes(request):
    """API-key protected; requires notes.read scope."""
    presented = request.headers.get("x-api-key", "")
    try:
        record = keys.verify(presented, required_scope="notes.read")
    except APIKeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    rows = notes.list("notes", tenant=record["tenant"])
    return {"tenant": record["tenant"], "notes": [r["data"] for r in rows]}


@app.get("/auth/login")
async def sso_login(request):
    _verifier, challenge = pkce_pair()
    url = authorization_url(OIDC, state="demo-state", nonce="demo-nonce", code_challenge=challenge)
    return {"authorization_url": url, "note": "mock IdP — no real provider is contacted"}


@app.get("/auth/mock-callback")
async def sso_mock_callback(request):
    """Simulate the IdP issuing an ID token, then validate it (RS256)."""
    import time

    now = int(time.time())
    token = sign_rs256(
        {
            "iss": OIDC.issuer,
            "aud": OIDC.client_id,
            "sub": "user-42",
            "email": "ada@acme.example",
            "tenant": "acme",
            "nonce": "demo-nonce",
            "iat": now,
            "exp": now + 600,
        },
        _idp_key,
        kid="demo-1",
    )
    claims = validate_id_token(
        token, JWKS, issuer=OIDC.issuer, audience=OIDC.client_id, nonce="demo-nonce"
    )
    audit.record(claims["sub"], "sso.login", "oidc", tenant=claims.get("tenant"))
    return {"user": claims["email"], "tenant": claims["tenant"], "via": "mock-oidc"}


@app.get("/mfa/enroll")
async def mfa_enroll(request):
    return {
        "secret": _mfa_secret,
        "provisioning_uri": provisioning_uri(_mfa_secret, "ada@acme.example", "Spanstack Demo"),
        "current_code_for_demo": totp_code(_mfa_secret),
    }


@app.post("/mfa/verify")
async def mfa_verify(request):
    body = await request.json()
    ok = verify_totp(_mfa_secret, str(body.get("code", "")))
    return JSONResponse({"verified": ok}, status_code=200 if ok else 401)


@app.get("/audit/verify")
async def audit_verify(request):
    ok, bad = audit.verify()
    return {"chain_ok": ok, "bad_entry": bad, "entries": len(audit.entries())}


# --- admin panel (Part 15), demo-token gated ------------------------------
def check_admin(request):
    if request.headers.get("x-admin-token") == "demo-admin-token":
        return {"name": "demo-admin", "roles": ["admin"]}
    return None


site = AdminSite(title="Enterprise SaaS Admin", audit=audit)
site.register(
    AdminModel(
        "users",
        [AdminField("name"), AdminField("email"), AdminField("role", choices=["admin", "member"])],
        records=[{"name": "Ada", "email": "ada@acme.example", "role": "admin"}],
        search_fields=["name", "email"],
    )
)
site.register(
    AdminModel(
        "tenants",
        [
            AdminField("slug"),
            AdminField("name"),
            AdminField("status", choices=["active", "suspended"]),
        ],
        records=[
            {"slug": "acme", "name": "Acme Inc", "status": "active"},
            {"slug": "globex", "name": "Globex GmbH", "status": "active"},
        ],
    )
)
site.mount(app, prefix="/admin", auth_checker=check_admin)

DEMO_API_KEY = _demo_key
