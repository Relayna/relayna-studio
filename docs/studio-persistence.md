# Studio PostgreSQL and Redis persistence

Since 1.6.0, Relayna Studio uses PostgreSQL and Redis together. PostgreSQL is the
authoritative system of record for the Studio control plane. Redis remains a
required low-latency transport and ephemeral-state service. Keep Studio's
stores separate from the task service's Spooltail or RabbitMQ + Redis
deployment. Studio reads portable history over the registered HTTP service.

## Storage ownership

| Data | Authority | Notes |
| --- | --- | --- |
| Registered services and provider configuration | PostgreSQL | Active environment/base-URL pairs are unique. Deletes retain a tombstone so event history keeps referential integrity. |
| Studio members and RBAC | PostgreSQL | Last-active-admin enforcement is transactionally serialized. |
| Operator settings | PostgreSQL | Failed-task email settings are relationally anchored and audited. |
| Events, pull cursors, task/service search projections | PostgreSQL | Event dedupe, projection update, cursor state, and outbox enqueue use database transactions. |
| Current and historical service health | PostgreSQL | Current state and retained history are both indexed. |
| Notification pending state, delivery and dedupe history | PostgreSQL | Multi-replica execution uses a PostgreSQL advisory lock. |
| Operator audit log | PostgreSQL | A database trigger rejects updates and deletes. |
| Incident identity, owner/lifecycle, grouping corrections and history | PostgreSQL | Counts/evidence are live reads; history and audit writes commit with state changes. |
| Browser sessions and OIDC login transactions | Redis | Opaque-token hashes retain the existing fixed TTL behavior. |
| SSE/pub-sub delivery | Redis | PostgreSQL outbox rows publish event payloads after commit. See task channel compatibility below. |
| Caches and short-lived coordination | Redis | No durable Studio state should rely solely on these keys. |
| SDK status, leases, workflows, dedupe and runtime stores | Redis | Unchanged; no SDK PostgreSQL dependency was added. |

## Database configuration and readiness

`RELAYNA_STUDIO_DATABASE_URL` is required by the production settings loader and
must use PostgreSQL. Both URL spellings are accepted; `postgresql://` is
normalized internally to `postgresql+asyncpg://`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `RELAYNA_STUDIO_DATABASE_URL` | none | Required async PostgreSQL connection URL. |
| `RELAYNA_STUDIO_DATABASE_POOL_SIZE` | `6` | Connections retained per backend process. Must be positive. |
| `RELAYNA_STUDIO_DATABASE_POOL_MAX_OVERFLOW` | `0` | Extra connections allowed per process. Must be nonnegative. |
| `RELAYNA_STUDIO_OUTBOX_RELAY_INTERVAL_SECONDS` | `0.25` | Active outbox poll interval. Idle polls back off to one second or the configured interval, whichever is longer. |

### Protecting a shared PostgreSQL server

**Check existing environment overrides before rollout.** Studio 1.18.0 used
10 retained connections plus 20 overflow. Explicit settings still win, including
old values in an environment file passed to Compose. Set both variables on all
backend processes. Keep the same explicit limits if rolling back to 1.18.0.
The schema stays at `0003_recovery`.

1. Subtract reserved slots, other applications' peak use, maintenance and
   safety headroom from the server limit. Allocate Studio only what remains.
   Include one-off migration and backfill clients separately.
2. Multiply the maximum simultaneous backend process count by the sum of pool
   size and overflow. Include every worker in each pod, autoscaling and rollout
   overlap. Four processes at the defaults can open 24 client connections.
   A fifth during a rollout raises that to 30. Keep the total within budget.
3. Use a dedicated non-superuser Studio login and have the database administrator
   enforce the aggregate budget with a role connection limit. A separate database
   on the same server still shares the server's connection slots.
4. Leave overflow at zero on a shared server. Pool exhaustion then queues new
   work in Studio. With periodic advisory-lock workers enabled, each process
   requires at least two slots so a lock holder can run queries. If this exceeds
   the budget, reduce simultaneous processes or provide more database capacity.
5. Canary the change. Refresh the service list while background jobs run and
   check readiness, feed lag, outbox age, pool timeouts and successful logins
   from another service. Verify the Studio login's session count and remaining
   server headroom during the rollout.

Scrape each backend process at `/metrics`. These metrics read local pool state
even when no connections are available. Alert on sustained pressure, for example
with this Prometheus rule in a rule group.

```yaml
- alert: StudioPostgresPoolPressure
  expr: relayna_studio_db_pool_checked_out / relayna_studio_db_pool_capacity >= 0.8
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: "Studio is using at least 80% of its PostgreSQL pool"
```

Watch `relayna_studio_db_pool_idle` for retained sessions and
`rate(relayna_studio_db_connections_opened_total[5m])` for connection churn.
Also monitor PostgreSQL itself for low free slots and rejected logins
(SQLSTATE `53300`). A process metric cannot see other services' pools.
Use an existing monitoring session to count client connections across databases.

```sql
SELECT usename, datname, client_addr, state, wait_event_type, count(*) AS sessions
FROM pg_stat_activity
WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()
GROUP BY usename, datname, client_addr, state, wait_event_type
ORDER BY sessions DESC;
```

### Refresh and background work

The service list and gateway export read health and event activity for all
requested services in a single PostgreSQL query. Missing evidence stays missing.
Periodic health refreshes process up to half the pool capacity concurrently
(with a maximum of ten services). Lock holders leave at least one slot for work.
Recovery polls every second when idle and every 200 ms after processing a plan.
An idle outbox can add up to one second of polling delay at the defaults.
Redis publishes share a three-second deadline per batch. Unattempted messages
stay pending and failed messages retain their retry schedule. A publish that
times out after Redis received it can be delivered again.

Capability and health refreshes update task search metadata only when the
service name or environment changes. Those edits remain atomic with the service
record; an unchanged refresh does not rewrite or lock retained task rows.
PostgreSQL task-index retention uses the existing expiry index and commits
deletes in batches of at most 1,000 rows. It skips rows locked by concurrent
writers and retries them on a later retention pass, checking their current
expiry before deletion. Tasks without an expiry are retained.

Background worker coordination keeps a session advisory lock on a dedicated
pooled connection while work is running, without holding a database transaction
open during upstream requests. An error during lock acquisition or release
invalidates that connection so an uncertain session lock cannot return to the
pool. These changes require no schema migration or configuration changes.

### Event ingestion and task channel compatibility

Pull sync reads up to 25 pages of 200 events per pass. If a feed has more
pages, Studio saves the original head and continuation in Redis for 24 hours.
The completed cursor advances only after reaching the previous cursor or the
end of the retained feed. Losing the continuation restarts the walk from the
head. New arrivals are picked up after the current walk finishes.

Compared with Studio 1.18.1, task channels and Redis task keys change only
when the service or task ID contains a colon. Upgraded readers filter retained
history and queued publications by both IDs. Finish upgrading all readers
before relying on isolation. Older readers can miss new publications for
these pairs and can still mix older events. HTTP cursors, SSE event payloads
and the PostgreSQL schema are unchanged.

Redis-only stores use `WATCH` and `MULTI`/`EXEC` for event writes. Check
restricted Redis ACLs for transaction support. Existing payloads without
history from an interrupted 1.18.1 write remain subject to their original
deduplication lifetime.

### Startup and readiness

Since 1.13.0, the backend automatically runs its bundled Alembic migrations to `head` during
application startup, before schema validation, authentication initialization, or
background workers. This applies to Docker, Compose, Kubernetes, and Python
launches. Fresh databases are initialized and already-current databases are a
no-op. PostgreSQL transaction advisory locking serializes concurrent replicas
and explicit Alembic commands. Failed upgrades roll back and abort startup;
unknown/newer revisions fail rather than downgrade. Fix the reported cause and
restart to retry.

The configured database role must own the Studio schema objects or have the
DDL privileges required by the bundled migrations. Back up before upgrades and
allow startup probes enough time for migration work and waiting replicas. Normal
deployment no longer needs a separate migration job; Compose waits for healthy
PostgreSQL and Redis, then the backend migrates itself. Explicit pre-deployment
upgrades remain supported, and legacy Redis backfill remains a separate
operator-controlled process.

`/readyz` checks PostgreSQL connectivity, the exact schema revision, and Redis;
`/livez` and `/healthz` only report process liveness. Deployment systems should
send traffic only after `/readyz` succeeds.

## Alembic operations

From `studio/backend/`, set `RELAYNA_STUDIO_DATABASE_URL` through your
secret manager. First inspect the target with `make db-current`. For a planned
upgrade, confirm the target database, backup and release before running
`make db-upgrade`. Check `make db-current` again. Studio 1.18.2 expects
`0003_recovery (head)`. A downgrade is a separate destructive rollback.

The backend image contains `alembic`, `alembic.ini`, and all revision files, so
the same operation can optionally be a one-shot deployment job. Set
`STUDIO_BACKEND_IMAGE` to the verified backend image from your deployment.

```bash
docker run --rm \
  -e RELAYNA_STUDIO_DATABASE_URL \
  "${STUDIO_BACKEND_IMAGE:?Set the verified backend image reference}" \
  alembic upgrade head
```

For each future schema change, edit the SQLAlchemy metadata, generate a new
revision against a disposable current database, review all generated DDL, and
exercise `upgrade head`, the supported downgrade, and `upgrade head` again on
real PostgreSQL. Never edit a revision after it has shipped.

The initial downgrade removes every Studio PostgreSQL table and is therefore
destructive. For `make db-migration-cycle`, set `RELAYNA_STUDIO_TEST_DATABASE_URL`
to a disposable database. All three steps use that URL even when
`RELAYNA_STUDIO_DATABASE_URL` points elsewhere. Direct Alembic commands require
`RELAYNA_STUDIO_DATABASE_URL` and no longer default to a local database.

## Release 1.12.0 schema upgrade and rollback

The coordinated 1.12.0 release requires the full chain
`0002_load_profiles -> 0003_incident_inbox -> 0003_recovery`.
The current backend expects exactly `0003_recovery`; 1.11.0 expects exactly
`0002_load_profiles`. Stop old backends in a maintenance window, back up both
stores and the settings encryption key, run `make -C studio/backend db-upgrade`,
confirm the head, then start only matching 1.12.0 backends/frontends. No mixed
schema-version rollout is supported. The released 1.12.0 image requires this
explicit migration; newer backends with startup migration support apply the
bundled chain automatically. Keep the maintenance window and backup procedure
when crossing schema versions.

Before downgrading, stop every backend/recovery worker, export Recovery reports
and Incident state/history, and reconcile accepted or ambiguous dispatch with
upstream services. Downgrade does not undo published retries. From
`studio/backend`, with `RELAYNA_STUDIO_DATABASE_URL` set:

```bash
# Recovery-only: drops recovery plans/claims, keeps Incident Inbox.
uv run alembic downgrade 0003_incident_inbox
# Full rollback to published 1.11.0: also drops Incident Inbox tables/history.
uv run alembic downgrade 0002_load_profiles
```

Choose the target appropriate to the rollback, rather than running both by
default. Recovery-only rollback requires a deliberately built intermediate
backend expecting `0003_incident_inbox`; neither released 1.11.0 nor 1.12.0 accepts
that head. For published 1.11.0 restore matching packages/images only after the
database reaches `0002_load_profiles`. Load profiles and earlier tables remain;
dropped Incident/Recovery data needs a backup to recover. Stop exported reliability
callbacks/rules when rolling back to a version without that endpoint. See the
[release procedure](releases.md#upgrading-to-1120) for the complete checklist.

## Incident Inbox state

Incident Inbox adds revision `0003_incident_inbox` after `0002_load_profiles`.
Backends with automatic startup migrations apply this revision as part of the
bundled chain; older releases require `alembic upgrade head` before deployment.
Startup/readiness requires the exact new head; coordinate backend deployment rather
than running mixed schema expectations indefinitely. Existing SDK stores and
Studio tables retain their formats and behavior.

`studio_incidents` stores stable grouping identities, normalized dimensions,
owner, status, revision, and merge redirects. `studio_incident_overrides` maps
explicitly split failure IDs within their original environment/service.
`studio_incident_history` records lifecycle and grouping changes, actor, note,
and before/after or source/target details. A database trigger rejects history
updates/deletes. Every operator change, its history, and its existing operator
audit entry share one transaction; a failure rolls them all back.

Discovery upserts never reset owner/status. A short PostgreSQL transaction
advisory lock serializes lifecycle/correction writes across replicas, and source
and target revision checks reject stale edits. Upstream network I/O occurs
before taking this lock. Counts, failure bodies, payloads, and traceback evidence
are not retained in these tables. Normalized error text is part of durable group
identity; include it in the same data-access and backup policy as operator notes.

Incident state/corrections/history currently have no automatic retention policy.
They survive service tombstoning and upstream evidence expiry. Back them up and
budget their growth alongside the unpruned operator audit log. Do not reuse
service/failure identities for different external records; split overrides refer
to their exact environment/service/failure identity.

An explicit downgrade from `0003_incident_inbox` to `0002_load_profiles` removes
only the three incident tables and history trigger/function, preserving older
Studio data. From the combined `0003_recovery` head, a one-revision downgrade
removes Recovery only and leaves Incident Inbox. Removing Incident permanently loses
incident ownership, lifecycle/history, and manual corrections. Export/backup
those tables before downgrading, and restore the matching backend/schema as a
coordinated operation. Upgrade/downgrade/upgrade was exercised on disposable
PostgreSQL with existing earlier tables; never use the destructive initial
downgrade as an operational shortcut.

## Transactional outbox and multi-replica workers

Event ingestion inserts the event, updates its search projection, and enqueues
service and task publication rows in one PostgreSQL transaction. The outbox
relay claims rows with `FOR UPDATE SKIP LOCKED`, commits only after Redis
publication succeeds, and retries failures with backoff. Multiple Studio
replicas may safely run relays concurrently.

Publication is at-least-once because a process can stop after Redis accepts a
message but before PostgreSQL records delivery. The stable event `dedupe_key`
is the consumer identity; REST history remains authoritative. Delivered outbox
rows are retained for seven days before the coordinated retention worker
removes them.

Pull sync, health refresh, retention, and failed-task notification scans use
PostgreSQL advisory locks. Only one replica performs each periodic pass, while
event uniqueness and row constraints remain the final concurrency guard.

Email delivery is not exactly-once unless the configured provider supports an
idempotency key. A process loss after the provider accepts a message but before
the delivery row commits can cause a retry and duplicate email. The durable
pending/delivery history prevents ordinary duplicate scans but cannot close
that external side-effect crash window.

## Redis backfill and maintenance-window cutover

Mixed old and new Studio versions are unsupported: old replicas write durable
state to Redis while 1.6.0 writes it to PostgreSQL. Use a short maintenance
window.

1. Stop every old Studio backend replica and confirm no Studio writer remains.
2. Save a Redis snapshot and a PostgreSQL backup. Record image digests and the
   exact Redis database/prefixes.
3. Run `alembic upgrade head` against the new PostgreSQL database.
4. If the old deployment used custom prefixes, export the same
   `RELAYNA_STUDIO_REGISTRY_PREFIX`, `RELAYNA_STUDIO_EVENT_STORE_PREFIX`,
   `RELAYNA_STUDIO_HEALTH_STORE_PREFIX` and
   `RELAYNA_STUDIO_TASK_SEARCH_INDEX_PREFIX` for both commands. The importer
   treats prefixes literally. Members and email notifications still use
   `studio:auth` and `studio:failed_task_email`. Validate the frozen Redis
   source without writing PostgreSQL:

   ```bash
   relayna-studio-migrate-redis \
     --redis-url "$RELAYNA_STUDIO_REDIS_URL" \
     --database-url "$RELAYNA_STUDIO_DATABASE_URL" \
     --validate-only
   ```

5. Check the counts against the intended namespace. Review any
   `stale_history_references` in the JSON output. These warnings identify
   missing events whose history lists can outlive their individual keys.
   Resolve every malformed record. `--allow-invalid` is an explicit emergency
   override and reports every skipped key; do not use it silently.
6. Run the same command without `--validate-only`. The importer reads only the
   configured control-plane families. Keep them separate from SDK runtime keys.
7. Record the returned source fingerprint, checksum, counts, invalid-key list,
   and tombstone-service count. Run the importer again and require
   `already_imported` with the same checksum.
8. Start only 1.6.0 replicas and require `/readyz` before enabling traffic.
   Compare service/member/event/task/health/notification counts and inspect
   representative records and the migration audit entry.

The importer is transactional and idempotent. It preserves event and task
history for deleted services by creating non-visible service tombstones. If
the Redis source changes after a completed import, a rerun fails rather than
silently combining snapshots. Backfilled event rows preserve each Redis event
key's remaining expiry. Event keys without expiry remain unbounded. The
importer uses ingestion time to order events for capped histories and
preserves the remaining lifetime of expiring email deduplication markers.

### Failed-task email markers

PostgreSQL already stores the service ID and failure ID separately. Upgrading
from Studio 1.18.1 requires no schema change or rewrite of pending batches.

The Redis-only compatibility worker keeps `notified:<service>:<failure>` when
neither ID contains a colon. Otherwise it uses `notified-v2:` followed by a
JSON array of the two IDs under the configured email prefix. The timestamp
and expiry policy are unchanged. An old marker such as `notified:a:b:c`
cannot tell the worker whether service `a` or `a:b` received the alert. The
worker leaves it to expire and may repeat an alert once after upgrade.
Older workers ignore the new markers, so rollback can also repeat alerts.

Backfill reads both formats. When both identify the same pair, the exact
marker supplies the delivery time and remaining TTL. An exact marker without
an expiry uses the importer's default deduplication window. Markers that
disappear during the scan are skipped.

A legacy key must match exactly one service prefix in the snapshot.
If validation reports an ambiguous key, check the
delivery log before importing. On a working copy of the snapshot, replace
the key with an exact marker such as `notified-v2:["a:b","c"]` only if the
log confirms that pair. Preserve the timestamp and remaining TTL. If the
owner is unknown, let the marker expire and expect a possible repeat email.
Validate the revised snapshot again before import.

## Backup, restore, and rollback

Back up both systems. PostgreSQL contains durable Studio data; Redis contains
active browser sessions, login transactions, live-delivery state, and caches.
For a PostgreSQL restore drill, set `BACKUP_DATABASE_URL` to the Studio source
and `RESTORE_DATABASE_URL` to a separate, empty test database. Use
[libpq connection URIs](https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-CONNSTRING-URIS)
(`postgresql://` or `postgres://`) for both. Studio's `postgresql+asyncpg://`
scheme is specific to SQLAlchemy. Use a fresh, private directory for the dump.

```bash
pg_dump --format=custom --file=relayna-studio.dump --dbname="${BACKUP_DATABASE_URL:?}" &&
  pg_restore --single-transaction --no-owner --dbname="${RESTORE_DATABASE_URL:?}" relayna-studio.dump
```

Test restores regularly and verify the Alembic revision, table counts,
append-only audit trigger, recent events, member/admin invariant, and `/readyz`.
Follow the Redis service's snapshot/AOF backup procedure separately.

Before any 1.6.0 write, rollback is: stop all new replicas, restore the
pre-cutover Redis snapshot, and start only the old image. After 1.6.0 accepts
writes, PostgreSQL contains state the old release cannot read. A rollback then
has a declared data-loss boundary unless an operator builds and validates a
reverse export for the exact incident. Do not run Alembic downgrade as a
rollback shortcut; the initial downgrade deletes the Studio database schema.

## Retention and audit

Event and task projection expiry follow the existing event/task TTL settings.
The coordinated retention pass also removes expired notification state,
30-day health history, and delivered outbox rows older than seven days. Current
health and service configuration remain until superseded or deleted.

The audit table records material registry, RBAC, settings, notification, and
failed-task operations. Synchronous upstream failed-task actions write a
`requested` record before the call and a `succeeded` or `failed` record after
it. Audit records are append-only and are not automatically pruned; size and
archive them according to the operator's compliance policy.

## Recovery ledger

Revision `0003_recovery` follows `0003_incident_inbox` and adds `studio_recovery_plans` and
`studio_recovery_claims`. They retain exact cohorts, dispatch intent, acceptance,
and observed outcomes, and reserve failure snapshots against overlapping plans.
Creation, controls, dispatch, and state transitions also write the operator audit
log. See [Recovery Center](studio-recovery-center.md) for crash/timeout behavior,
backup and downgrade guidance. Downgrading drops recovery history and reservations;
stop all recovery workers and export reports first.

## Reliability goals and delivery

Reliability goals use versioned `reliability:v1:<goal-id>` rows in the existing
`studio_operator_settings` table. Each JSON document contains immutable goal
configuration and bounded delivery diagnostics (the last 100 alert episodes plus
counters). PostgreSQL row locks serialize duplicate callbacks across replicas.
No migration is required. Configuration and receipts persist until goal deletion;
mutation and delivery audits use the existing audit log. These records are not a
business-work ledger or a substitute for external alert history. See
[Reliability goals](studio-reliability.md) for the at-least-once delivery boundary.

## Doctor evidence retention

Feature 07 reuses the existing event, health and outbox read models. It adds no
SQL migration, changes no existing event envelope and does not extend history.
Service event samples are limited to 20 records; outbox samples use the existing
pending availability index with a 101-row limit. Outbox sample age is not an
exact total or a global oldest-age guarantee.

Optional refresh and email-provider-acceptance observations are stored in Redis
under `<event_store_prefix>:doctor:pull:<service_id>:{attempt,outcome,success}`
and `<failed_task_email_prefix>:doctor:delivery:{attempt,outcome,success}`.
Each key expires after seven days. Writes have a 250 ms budget and are best
effort: evidence failures do not fail ingestion or delivery. Failed attempts
preserve the last success timestamp; absent/expired evidence remains unknown.
These observations are auxiliary operational evidence, not durable audit or a
complete notification-attempt history. No payloads, recipients, API keys or
provider URLs are recorded there. Existing PostgreSQL notification delivery and
audit persistence remain unchanged.

## Shared observability connections

[Observability profiles](studio-observability-profiles.md) retain versioned
connection settings in `studio_operator_settings`, with credentials encrypted
using `RELAYNA_STUDIO_SETTINGS_ENCRYPTION_KEY`. Services retain optional
`profile_id` references in their existing provider JSON fields. No SQL revision
is required. Back up the key and database together through the existing secret
backup process; detach bound services before rolling back to an older backend.
