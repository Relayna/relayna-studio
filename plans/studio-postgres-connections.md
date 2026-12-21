# Bound Studio's PostgreSQL connections

A dashboard refresh for 20 services must use a constant number of queries and
leave capacity for another application on a shared server. Compare with
`studio-v1.18.0`. Keep health evidence, authorization, recovery intents, outbox
retries and advisory lock ownership intact. No schema or data migration.

From the repository root with disposable PostgreSQL and Redis as in CI, run
`make -C studio/backend sync` and `make -C studio/backend db-upgrade`.

1. Add real database regressions in `test_postgres_persistence_integration.py`.
   Count statements and concurrent checkouts, compare health with individual
   reads, and exercise saturation and release. Run `make -C studio/backend integration`.
2. Batch PostgreSQL reads in health and database stores. Bound pool defaults,
   worker lock concurrency, idle polling and Redis waits. Expose process metrics.
   Repeat the shared server experiment with a second non-superuser login.
3. Document deployment budgets, alerts and rollback. Run the backend, repository
   and strict documentation checks in AGENTS.md. Keep explicit pool caps when
   rolling back, since the released defaults allow 30 sessions per process.

## Progress

Reproduced login rejection with the release and confirmed that the checkout
and pool-limit regressions failed before the change. Implemented the pool,
batch read, worker, telemetry and deployment changes. The backend suite passed
848 tests with 98.42% coverage. All 11 repository checks and the strict docs
build passed.

## Surprises & Discoveries

The dashboard hit 30 sessions without any telemetry provider. A coordinator
needs another connection for work while its advisory lock is held.

## Decision Log

Use six sessions and no overflow by default based on the isolated reproduction.
Production needs a budget across all processes, including rollout overlap.

## Outcomes & Retrospective

On disposable PostgreSQL 16 with 34 slots, three reserved and one observer,
the released code denied two of three concurrent login attempts from another
database. The same three attempts succeeded after the change. Both roles were
non-superusers. Twenty synthetic services had no telemetry configured.

With 100,000 events and periodic workers paused, a single list request under
the old 10 + 20 settings used two statements and peaked at one connection.
With four independent Studio app pools at the new defaults and workers on,
120 overlapping list and export requests and 12 readiness probes succeeded.
The peak was 24 client connections. All 20 sampled logins from the second
service succeeded. Count only client backends when measuring pool size.
PostgreSQL also used parallel workers for the event aggregate.

Production rollout and incident-time measurements remain unverified. Follow
the [deployment checks](../docs/studio-persistence.md#protecting-a-shared-postgresql-server)
to set the aggregate budget, canary the backend and install the alert.
