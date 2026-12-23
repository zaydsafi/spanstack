# Enterprise CLI (Milestone 11): tenant / audit / admin / sso / keys.
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _tenant_db(args: argparse.Namespace) -> str:
    return args.db or os.environ.get("SPANSTACK_TENANT_DB", "spanstack-tenants.sqlite3")


def _audit_db(args: argparse.Namespace) -> str:
    return args.db or os.environ.get("SPANSTACK_AUDIT_DB", "spanstack-audit.sqlite3")


def _keys_db(args: argparse.Namespace) -> str:
    return args.db or os.environ.get("SPANSTACK_KEYS_DB", "spanstack-keys.sqlite3")


def _cmd_tenant(args: argparse.Namespace) -> int:
    from spanstack_enterprise import TenantStore

    store = TenantStore(_tenant_db(args))
    try:
        if args.action == "create":
            tenant = store.create(args.slug, args.name or args.slug)
            print(json.dumps(tenant.to_dict(), indent=2))
        elif args.action == "list":
            for tenant in store.list():
                print(f"{tenant.slug}\t{tenant.status}\t{tenant.name}")
        elif args.action == "suspend":
            tenant = store.suspend(args.slug)
            print(f"suspended {tenant.slug}")
        elif args.action == "export":
            print(json.dumps(store.export_tenant(args.slug), indent=2))
        elif args.action == "delete":
            if not args.yes:
                # Usage error (2), not runtime: destructive actions are
                # confirmed by flag, never by an interactive prompt.
                print(
                    "error: pass --yes to delete a tenant "
                    f"(spanstack tenant delete {args.slug or '<slug>'} --yes)",
                    file=sys.stderr,
                )
                return 2
            print("deleted" if store.delete(args.slug) else "not found")
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


def _cmd_audit(args: argparse.Namespace) -> int:
    from spanstack_enterprise import AuditLog

    log = AuditLog(_audit_db(args))
    try:
        if args.action == "verify":
            ok, bad = log.verify()
            print("audit chain OK" if ok else f"audit chain BROKEN at entry {bad}")
            return 0 if ok else 1
        text = log.export(args.format)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            print(text)
        return 0
    finally:
        log.close()


def _cmd_admin(_args: argparse.Namespace) -> int:
    print("Spanstack Admin (Part 15) — mount in your app:")
    print("  from spanstack_enterprise import AdminSite, AdminModel, AdminField")
    print("  site = AdminSite(audit=audit_log)")
    print("  site.register(AdminModel('users', [AdminField('name'), ...]))")
    print("  site.mount(app, prefix='/admin', auth_checker=check_admin)")
    print("Routes: dashboard, CRUD list/forms, bulk actions, CSV/XLSX export,")
    print("users/roles/tenants screens, settings editor. See docs/enterprise.md.")
    return 0


def _cmd_sso(args: argparse.Namespace) -> int:
    from spanstack_enterprise import OAUTH_PRESETS

    if args.provider:
        preset = OAUTH_PRESETS.get(args.provider)
        if preset is None:
            print(
                f"error: unknown provider {args.provider!r}; "
                f"choose one of: {', '.join(sorted(OAUTH_PRESETS))}",
                file=sys.stderr,
            )
            return 2
        print(json.dumps({args.provider: preset}, indent=2))
        return 0
    print("SSO support (see docs/enterprise.md for the honest matrix):")
    print("  OIDC authorization-code + PKCE, RS256 ID-token validation: TESTED-MOCK")
    print("  OAuth2 presets (google/microsoft/github): config shapes, TESTED-MOCK")
    print("  SAML 2.0 SP: SUBSET (no XML canonicalization/encryption/metadata)")
    print("  LDAP / WebAuthn-passkeys: PLANNED stubs")
    print(f"  presets: {', '.join(sorted(OAUTH_PRESETS))}")
    return 0


def _cmd_keys(args: argparse.Namespace) -> int:
    from spanstack_enterprise import APIKeyManager

    manager = APIKeyManager(_keys_db(args))
    try:
        if args.action == "create":
            plaintext, record = manager.create(
                args.name or "key", args.scope or [], tenant=args.tenant
            )
            print(f"id: {record['id']}")
            print(f"key (shown once): {plaintext}")
        elif args.action == "list":
            for record in manager.list(tenant=args.tenant):
                state = "revoked" if record["revoked"] else "active"
                print(f"{record['id']}\t{state}\t{record['name']}\t{record['scopes']}")
        elif args.action == "revoke":
            print(
                "revoked"
                if manager.revoke(args.key_id or args.name or "")
                else "not found / already revoked"
            )
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        manager.close()


def add_enterprise_commands(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    tenant = sub.add_parser("tenant", help="Manage tenants (Milestone 11)")
    tenant.add_argument("action", choices=["create", "list", "suspend", "export", "delete"])
    tenant.add_argument("slug", nargs="?", help="Tenant slug")
    tenant.add_argument("--name", help="Display name (create)")
    tenant.add_argument("--db", help="Tenant registry SQLite path")
    tenant.add_argument("--yes", action="store_true", help="Confirm delete")
    tenant.set_defaults(func=_cmd_tenant)

    audit = sub.add_parser("audit", help="Audit log verify/export (Milestone 11)")
    audit.add_argument("action", choices=["verify", "export"])
    audit.add_argument("--db", help="Audit SQLite path")
    audit.add_argument("--format", choices=["json", "csv"], default="json")
    audit.add_argument("--out", help="Write export to this file")
    audit.set_defaults(func=_cmd_audit)

    admin = sub.add_parser("admin", help="Admin panel info (Part 15)")
    admin.set_defaults(func=_cmd_admin)

    sso = sub.add_parser("sso", help="SSO config check / provider presets")
    sso.add_argument("--provider", help="Show one provider preset (google/microsoft/github)")
    sso.set_defaults(func=_cmd_sso)

    keys = sub.add_parser("keys", help="API key management (Milestone 11)")
    keys.add_argument("action", choices=["create", "list", "revoke"])
    keys.add_argument("name", nargs="?", help="Key name (create)")
    keys.add_argument("--key-id", help="Key id (revoke)")
    keys.add_argument("--scope", action="append", help="Scope (repeatable, create)")
    keys.add_argument("--tenant", help="Tenant slug scope")
    keys.add_argument("--db", help="Keys SQLite path")
    keys.set_defaults(func=_cmd_keys)
