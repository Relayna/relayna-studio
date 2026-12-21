# Relayna Studio

Find a task across Relayna services, follow its execution and decide whether it
is safe to retry. Studio brings the service registry, task history, telemetry
and recovery controls into one operator console.

[Try the console](docs/operator-tour.md) · [Documentation site](https://relayna.github.io/relayna-studio/) · [Start a connected instance](docs/getting-started.md) · [Guide index](docs/index.md) · [Upgrade](docs/releases.md#upgrading-to-studio-1181)

[![Studio Task Detail showing the Reports API timeout, correlation batch-17 and one dead-letter message](docs/assets/images/studio/v1.16.0/task.png)](docs/assets/images/studio/v1.16.0/task.png)

*Studio [1.16.0](https://github.com/Relayna/relayna-studio/releases/tag/studio-v1.16.0)
at `f6add6a`, with local synthetic data. The renderer timed out. Inspect the
timeline and failure record before deciding whether to repeat the work.*

## Try a failed task locally

Use Make, Node.js 24.22.1 (see [the Node pin](apps/studio/.nvmrc)) and npm.
Run from the root of this checkout. This documentation helper serves the
production frontend on loopback with fixed read responses. It needs no account,
database or running service and rejects all writes.

```bash
make -C apps/studio sync
make -C apps/studio build
node scripts/studio-docs-tour.mjs
```

Open `http://127.0.0.1:22173/services`. Choose **demo** in **Environment**,
enter `report-042` in **Find task** and press Enter. Expect one Reports API
match. Choose **Open Task Detail** and [follow the evidence](docs/operator-tour.md#read-the-timeline).
Stop the helper with Ctrl+C. Only the illustrated reads are included.

## Connect your services

The React frontend sends same-origin requests to the Python backend. Studio
stores durable registry, search and audit data in PostgreSQL. Redis supports
sessions, live updates and caches. Services advertise their own capabilities.
Your role and the service's supported operations both matter.

1. [Set up Studio](docs/getting-started.md) with the standalone Compose stack
   or from source. Verify readiness and sign-in before adding a service.
2. [Register a service](docs/operator-tour.md#register-a-service) and check
   reachability, capability discovery and the freshness of its observations.
3. [Investigate a failure](docs/operator-tour.md#find-one-task). Check the
   scope, payload and prior attempts before using [Recovery Center](docs/studio-recovery-center.md).

## Inspect a task in Studio 1.18.1

Deploy the backend and frontend together. On shared PostgreSQL servers,
[check the connection budget](docs/studio-persistence.md#protecting-a-shared-postgresql-server)
before upgrading. Refresh registrations when a service changes its capabilities.
The [service API guide](docs/studio-backend.md#portable-service-discovery-and-history)
covers discovery, status and cursor replay on Spooltail and RabbitMQ + Redis.
See [task inspection](docs/studio-frontend.md#portable-services) for
standard, interactive and conversational examples. Use the
[Interaction Timeline](docs/operator-tour.md#inspect-an-interactive-task)
to check how a worker handled an answer or approval. For conversations,
[compare published versions](docs/operator-tour.md#compare-published-content)
and inspect usage for each revision.

To [follow a Bridge task](docs/studio-frontend.md#follow-a-bridge-task),
start the SDK 1.19.0 report demo and configure
[protected reads](docs/studio-backend.md#read-a-protected-bridge-service).
Submit from the original client and open the returned task ID in Studio.
Check progress and the final result. If an external operation reports
`outcome_unknown`, reconcile it with the upstream service before acting.

Administrators with [delegated task controls](docs/studio-backend.md#delegate-portable-task-actions)
can approve, deny or request graceful cancellation on supported tasks.
These controls are off by default. Use the originating client for other
interactions, including questions and conversation messages.

## Find the owner

| Work | Start here |
| --- | --- |
| Browser routes, filters and operator actions | [Frontend guide](docs/studio-frontend.md) and [React source](apps/studio/src) |
| Studio APIs, authentication and storage | [Backend guide](docs/studio-backend.md), [persistence](docs/studio-persistence.md) and [Python source](studio/backend/src/relayna_studio) |
| Standalone deployment and release artifacts | [Compose file](studio/compose.yaml) and [releases](docs/releases.md) |
| Task submission, worker integration and event history | [Gateway](https://github.com/Relayna/relayna-gateway), [SDK](https://github.com/Relayna/relayna-sdk) and [Spooltail](https://github.com/Relayna/relayna-spooltail) |
| Full stack and runnable examples | [Relayna map](https://github.com/Relayna/relayna), [Deploy](https://github.com/Relayna/relayna-deploy) and [Examples](https://github.com/Relayna/relayna-examples) |

## Verify documentation

From the repository root, use uv to run the same strict build as CI.
The generated site starts at `site/index.html`.

```bash
uvx --with mkdocs-material==9.7.7 mkdocs==1.6.1 build --strict
uvx --with mkdocs-material==9.7.7 mkdocs==1.6.1 serve -a 127.0.0.1:22174
```

Visit `http://127.0.0.1:22174/` and stop the preview with Ctrl+C. For code
changes, read [AGENTS.md](AGENTS.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
