# Guide a Studio operator from registration to a recovery decision

Maintain this ExecPlan under [PLANS.md](../PLANS.md).

## Purpose / Big Picture

A reader can inspect a synthetic failure in the released Studio interface,
configure a real service separately, and decide when to stop before retrying.

## Progress

- [x] (2026-12-13 09:24Z) Verified remote main and studio-v1.16.0 both resolve to f6add6a. Reviewed Gateway guides and the existing Studio tour.
- [x] (2026-12-13 09:31Z) Captured eight release screens and checked at 390 CSS pixels.
- [x] (2026-12-13 09:34Z) Connected the README, site navigation, setup and investigation guides.
- [x] (2026-12-13 09:35Z) Ran pre-push checks, strict site build, link and browser checks.
- [x] (2026-12-13 09:37Z) Rechecked mobile and desktop rendering, search and read-only fixture behavior.

## Surprises & Discoveries

The existing 1.11 tour predates the current navigation and typography.
The Compose example callback targets the development frontend port.
Integration tests require a migrated database. A clean test database passed
after the CI migration cycle. Ten frontend tests exceeded their time limits
under heavy host load and passed with two workers.

## Decision Log

On 2026-12-13 Codex chose to serve the built frontend with local, synthetic
read responses for the tour. This lets readers reproduce the same failure
without accounts or downstream writes. Keep deployment instructions separate.

On 2026-12-13 Codex added a separate check with the bundled Orders API to
verify real registration and explain why search needs an event source.

## Outcomes & Retrospective

The UI exercise ends at a disabled Retry. Real local registration, health,
Doctor and direct task reads succeeded in an isolated operator sandbox.
External identity, providers and destructive actions remain untested.

## Context and Orientation

The React UI in apps/studio requests data from the Python backend in
studio/backend. It associates service and task IDs with execution history.
A failed task snapshot and a dead-letter queue entry have different IDs and
different recovery operations.

## Compatibility Boundary

Document studio-v1.16.0. No changes to shipped code, API, persistence,
deployment, publishing, permissions or production freeze manifests.

## Plan of Work

Provide a standalone documentation fixture, verify labels in the built UI,
and place annotated screenshots under docs/assets. Link the new walkthrough
from README.md, docs/index.md, mkdocs.yml and the frontend reference. Preserve
the operational and upgrade references.

## Concrete Steps

From repository root use Node 24.22.1 and uv. Run make -C apps/studio sync,
make -C apps/studio build and the local tour command in the README.
Inspect Services, Task Search and failure evidence on desktop and mobile.
Run uvx --with mkdocs-material==9.7.7 mkdocs==1.6.1 build --strict.

## Validation and Acceptance

Check rendered links, image targets, readable themes and copyable commands.
With disposable PostgreSQL 16 and Redis 7 set RELAYNA_STUDIO_TEST_DATABASE_URL
and RELAYNA_STUDIO_TEST_REDIS_URL. Point RELAYNA_STUDIO_DATABASE_URL
at that same disposable test database. Run make -C studio/backend sync
and make -C studio/backend db-migration-cycle before
bash .codex/skills/code-change-verification/scripts/run.sh (format, lint,
typecheck, backend and root tests), make -C apps/studio coverage and
make -C apps/studio build. Expect successful exits and a docs-only diff.

## Idempotence and Recovery

Stop the local server and remove only this run's disposable containers.
Rebuild from this documentation checkout to retry. Never point integration tests at shared data.

## Artifacts and Notes

See [the capture record](../docs/operator-tour.md#capture-record).
All 784 backend, 11 repository and 421 frontend tests passed. The strict build
and link checks covered 18 pages and 32 external URLs. Browser checks covered
desktop and mobile search results, evidence panels and disabled actions.

## Interfaces and Dependencies

Use existing Node, Material and MkDocs versions. The documentation fixture
must bind only to loopback, reject writes and never proxy to a live service.
