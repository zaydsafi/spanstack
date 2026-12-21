# Deployment

Milestone 12 deployment tooling lives in `spanstack_cli.deploy`
(`packages/spanstack-cli/src/spanstack_cli/deploy.py`). It **generates and
statically validates templates; it deploys nothing.** Docker is not
available in the authoring VM (docker build: **NOT-RUN**), no cluster
was contacted, and no platform account was used — every generated
target is **STRUCTURAL** until you build/apply it in your own CI.

## Generate a bundle

```python
from spanstack_cli.deploy import generate_all, check_deployment, deployment_plan

generate_all("deploy/", "myapp", "registry.example.com/myapp:1.2.3")
print(check_deployment("deploy/"))  # static lint, dry-run
print(deployment_plan("deploy/", target="kubernetes"))
```

The bundle contains:

| File | What |
| --- | --- |
| `Dockerfile` | multi-stage, non-root (uid 10001), `HEALTHCHECK` on `/health/live` |
| `docker-compose.yml` | app + Postgres + Redis cache + queue worker, healthchecks, resource limits, `${VAR:?}` secret references |
| `k8s/*.yaml` | Deployment (rolling, probes, limits, `runAsNonRoot`, `secretKeyRef`), worker, Service, HPA, ConfigMap, Secret template, Ingress, NetworkPolicy — same labels/probes/secret shape as the Milestone 11 `spanstack_enterprise.scaling.kubernetes_manifests` |
| `helm/<app>/` | Helm chart mirroring the k8s manifests (`existingSecret`, never values with secrets) |
| `terraform/` | module **skeleton** — no provider configured, not `terraform validate`d |
| `.github/workflows/ci.yml`, `.gitlab-ci.yml` | test/lint/build, deploy gated (environment / manual) |
| `fly.toml`, `render.yaml`, `railway.toml`, `Procfile` | platform configs, **STRUCTURAL** |
| `.env.example`, `SECRETS-CHECKLIST.md` | env schema + secrets checklist |

## Check / plan (dry-run)

`check_deployment(path)` lints a bundle: YAML structure (PyYAML when
importable, otherwise a minimal structural check — tabs, indentation,
mapping colons; not a full parser), secret **values** in files,
Deployment probes/resource limits/non-root, image pinning (no
`:latest`, tag or digest required), and Dockerfile rules
(`validate_dockerfile`). `deployment_plan(...)` adds ordered steps and
optional env validation. Neither executes anything.

## Environment and secrets

`ENV_SCHEMA` + `validate_env(env, production=True)` check required
keys, `SECRET_KEY` length, patterns, placeholder values, and prod
rules (`APP_ENV=production`, no debug logging, `ALLOWED_HOSTS` set).
Secret values are never echoed. `config_diff(dev, prod)` diffs two
env mappings with secrets redacted to presence-only.
`secrets_checklist()` is the pre-deploy list: secret-store-only
values, no secrets in git/images/values files, masked CI secrets,
TLS, rotation, encrypted backups, least-privilege deploy credentials.

## Rollout plans

`rollout_plan("blue-green" | "canary", ...)` returns steps, health
gates (error rate, p95, `/health/ready`, queue drain) and the rollback
move. It is a plan generator — traffic shifting is your platform's
job (service selector switch, ingress weights, Argo Rollouts, …).

## Zero-downtime migrations

Expand → migrate → contract:

1. **Expand**: additive-only schema change (new nullable
   columns/tables, concurrent indexes where supported). Old code must
   run on the new schema.
2. Deploy code that writes both shapes; backfill in small batches;
   dual-read with fallback.
3. Verify counts/checksums; switch reads behind a flag.
4. **Contract** in the *next* release, after the rollback window:
   drop old columns/constraints. Never rename/drop in the release
   that stops using it.

Migrations run as a one-off job, are idempotent/resumable, take no
long table locks, and every release keeps N-1 code compatible with
the schema so rollback is code-only. SQLite is single-writer: use WAL
+ short transactions, or move to Postgres before multi-replica writes.
(The same text is `deploy.ZERO_DOWNTIME_MIGRATION_GUIDANCE`.)

## Backup / restore

`create_backup(sources, out.tar.gz)` snapshots SQLite databases via
the sqlite3 backup API (consistent while open) and tars files with a
`manifest.json` of SHA-256 checksums. `restore_backup(archive, dest)`
verifies every checksum, refuses absolute/`..`/symlink members
(path-traversal-safe), and refuses to overwrite unless asked.
Round-trip is covered by tests. Encrypt backups at rest and keep
backup credentials separate from app credentials.
