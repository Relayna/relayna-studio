# Studio Deployment

This file documents the internal deployment model for Relayna Studio after
feature 11. It is internal-only and must not be published under `docs/`.

## Boundary

- `relayna` remains the SDK/runtime package consumed by downstream services.
- Studio backend is packaged separately in `studio/backend/` as
  `relayna-studio` with import root `relayna_studio`.
- Studio frontend remains the SPA in `apps/studio/`.
- PostgreSQL is Studio's durable authority; Redis remains the live/ephemeral
  service. SDK runtime persistence is unchanged and Redis-only.
- Image publication, registry promotion, Kubernetes manifests, and Helm charts
  remain outside this repository; `studio/compose.yaml` is the executable local
  and single-host reference topology.

## Source Build Targets

Build both images from the repo root:

```bash
docker build -f studio/backend/Dockerfile -t relayna-studio-backend .
docker build -f apps/studio/Dockerfile -t relayna-studio-frontend .
```

## Backend Runtime Config

Required for all deployments:

- `RELAYNA_STUDIO_DATABASE_URL`
- `RELAYNA_STUDIO_REDIS_URL`

Entra is the default. Configure the [required Entra settings](../docs/studio-backend.md#required-when-using-entra-the-default)
and mount the certificate and private key at the configured paths. Follow
[Studio Entra Authentication](../docs/studio-entra-auth.md) for admin bootstrap.

The local examples below use a shared sandbox administrator. Export
`RELAYNA_STUDIO_OPERATOR_TOKEN` from a secret manager in the backend and
verification shells. It must start with `op_live_` and contain at least 24
characters. Keep this credential out of the frontend environment.

Optional:

- `RELAYNA_STUDIO_HOST`
- `RELAYNA_STUDIO_PORT`
- `RELAYNA_STUDIO_DATABASE_POOL_SIZE`
- `RELAYNA_STUDIO_DATABASE_POOL_MAX_OVERFLOW`
- `RELAYNA_STUDIO_OUTBOX_RELAY_INTERVAL_SECONDS`
- `RELAYNA_STUDIO_FEDERATION_TIMEOUT_SECONDS`
- `RELAYNA_STUDIO_EVENT_STORE_PREFIX`
- `RELAYNA_STUDIO_EVENT_STORE_TTL_SECONDS`
- `RELAYNA_STUDIO_EVENT_HISTORY_MAXLEN`
- `RELAYNA_STUDIO_PUSH_INGEST_ENABLED`
- `RELAYNA_STUDIO_PULL_SYNC_INTERVAL_SECONDS`
- `RELAYNA_STUDIO_HEALTH_STORE_PREFIX`
- `RELAYNA_STUDIO_HEALTH_REFRESH_INTERVAL_SECONDS`
- `RELAYNA_STUDIO_CAPABILITY_STALE_AFTER_SECONDS`
- `RELAYNA_STUDIO_OBSERVATION_STALE_AFTER_SECONDS`
- `RELAYNA_STUDIO_WORKER_HEARTBEAT_STALE_AFTER_SECONDS`
- `RELAYNA_STUDIO_TASK_SEARCH_INDEX_PREFIX`
- `RELAYNA_STUDIO_TASK_INDEX_TTL_SECONDS`
- `RELAYNA_STUDIO_RETENTION_PRUNE_INTERVAL_SECONDS`
- `RELAYNA_STUDIO_CAPABILITY_REFRESH_ALLOWED_HOSTS`
- `RELAYNA_STUDIO_CAPABILITY_REFRESH_ALLOWED_NETWORKS`

The container entrypoint serves `uvicorn relayna_studio.asgi:app` and keeps all
Studio backend routes under `/studio/*`.

The application lifespan automatically upgrades PostgreSQL to the bundled
Alembic head before workers or HTTP traffic start. Compose uses the same startup
path; a separate migration container or Kubernetes init job is optional. All
replicas and explicit Alembic commands share a PostgreSQL transaction advisory
lock. An upgrade failure rolls back and aborts startup. Grant the configured
database role the required schema ownership/DDL privileges and budget startup
probes for migration duration and lock waits. Back up before schema upgrades;
keep old and new schema-expecting backends out of the same rollout. See
`docs/studio-persistence.md` for manual commands, Redis backfill, and rollback.

The capability refresh allowlist variables are the shared Studio backend egress
policy for registered service URLs, Loki URLs, and Prometheus URLs. For AKS DNS
names, allow suffixes such as `.svc.cluster.local`; for literal private IP URLs,
allow the required CIDR explicitly. Push ingestion is disabled by default, so the
default internal deployment should rely on pull sync unless
`RELAYNA_STUDIO_PUSH_INGEST_ENABLED=true` is set intentionally.

## Frontend Single-Origin Routing

- The frontend container serves the built SPA with Nginx.
- `/studio/*` is proxied to `${STUDIO_BACKEND_UPSTREAM}`.
- All non-asset SPA routes fall back to `index.html`, preserving BrowserRouter
  deep links such as `/services` and `/tasks/search`.
- The React app keeps the same-origin API contract and continues to fetch
  `/studio/*` directly from the browser origin.

Recommended frontend runtime env:

- `STUDIO_BACKEND_UPSTREAM=studio-backend:8000`
- `PORT=80`

## Local Source Run

Run from the repository root. Export both database URLs for your local
PostgreSQL and Redis instances, then start the backend:

```bash
RELAYNA_STUDIO_AUTH_MODE=operator \
RELAYNA_STUDIO_HOST=127.0.0.1 RELAYNA_STUDIO_PORT=8000 \
uv run --project studio/backend python -m relayna_studio
```

Frontend dev server from source:

```bash
STUDIO_BACKEND_URL=http://127.0.0.1:8000 npm --prefix apps/studio run dev
```

## Example Container Topology

```text
browser
  -> studio-frontend (Nginx, public origin)
       /                -> static SPA assets
       /services        -> SPA fallback -> index.html
       /tasks/search    -> SPA fallback -> index.html
       /studio/*        -> proxy -> studio-backend
  -> studio-backend (FastAPI + PostgreSQL durable stores + Redis live transport)
       /studio/*        -> Studio API routes
  -> PostgreSQL
  -> Redis
```

## Verification Steps

Use the images built above. Export the PostgreSQL and Redis URLs with hosts
reachable from the backend container (for example, `host.docker.internal`
on Docker Desktop). Run these commands in the same shell with the operator
token exported. Only the loopback ports are published.

```bash
docker network create studio-check
docker run --rm -d --name studio-backend --network studio-check -p 127.0.0.1:8000:8000 \
  -e RELAYNA_STUDIO_DATABASE_URL -e RELAYNA_STUDIO_REDIS_URL \
  -e RELAYNA_STUDIO_AUTH_MODE=operator -e RELAYNA_STUDIO_OPERATOR_TOKEN \
  relayna-studio-backend

docker run --rm -d --name studio-frontend --network studio-check -p 127.0.0.1:8080:80 \
  -e STUDIO_BACKEND_UPSTREAM=studio-backend:8000 \
  relayna-studio-frontend
```

After startup, run this check with Bash, curl and jq. Both API paths must
reject anonymous reads and return a service list with the operator token.
Both deep links must serve the same SPA shell as `/index.html`.

```bash
(
  set -euo pipefail
  tmp=$(mktemp -d)
  trap 'rm -r "$tmp"' EXIT
  for origin in http://127.0.0.1:8000 http://127.0.0.1:8080; do
    url="$origin/studio/services"
    code=$(curl -sS -o /dev/null -w '%{http_code}' "$url")
    test "$code" = 401
    curl -fsS "$url" --header @- <<< "Authorization: Bearer ${RELAYNA_STUDIO_OPERATOR_TOKEN:?}" |
      jq -e '(.services | type == "array") and (.count == (.services | length))'
  done

  frontend=http://127.0.0.1:8080
  curl -fsS "$frontend/index.html" -o "$tmp/index.html"
  grep -q 'id="root"' "$tmp/index.html"
  for path in /services /tasks/search; do
    curl -fsS "$frontend$path" -o "$tmp/page"
    cmp "$tmp/index.html" "$tmp/page"
  done
)
```

Remove the local verification containers and network when finished.

```bash
docker stop studio-frontend studio-backend
docker network rm studio-check
```
