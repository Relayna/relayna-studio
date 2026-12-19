# Inspect and operate Bridge tasks

An authorized operator should be able to open a protected portable task by
service and task ID, follow progress and reconcile its final state on either
backend. Preserve ordinary services, stored history and registry records from
`studio-v1.17.0`. No SDK upgrade or data migration is required.

## Steps

From the repository root use the versions and commands in AGENTS.md. Use
disposable PostgreSQL and Redis for the migration cycle and backend tests.
Run the SDK 1.19.0 examples separately with disposable RabbitMQ + Redis
and Spooltail 0.1.0. Use synthetic tasks only.

1. Bind discovery and task reads to deployment credentials in the registry
   and federation clients. Verify successful reads, denied access and export
   isolation using the protected demo in the backend guide.
2. Check progress, errors, live updates, replay and fallback in Task Detail.
   Run frontend checks and inspect desktop and phone layouts.
3. Gate approval decisions and cancellation on server policy and fresh task
   evidence. Check denial, audit, stale confirmations and repeated requests.
   Run both suites and the strict documentation build.

## Progress

Read bindings, portable update signals and Task Detail implemented.
Verified opt-in approval, denial and cancellation on both brokers.

## Surprises & Discoveries

Studio's pinned SDK already accepts the released service profiles. The
single-user Bridge HTTP example also protects discovery.

## Decision Log

Use exact registry ID, environment and base URL bindings. Keep read tokens
separate from action credentials. Ship the paired Studio components in 1.18.0.

## Outcomes & Retrospective

The SDK 1.19.0 HTTP, MCP, SSE, job and effect adapters returned final
text on both brokers. Desktop and phone checks covered a mid-stream reload,
reported progress and all three decisions. A single durable reservation
prevents racing operators from repeating the command. The HTTP cancellation
API cannot guarantee the remote operation stopped.

Remove the new deployment settings and restart to disable authenticated
reads. Roll back the Studio images together. Keep service workers and
running tasks on their original brokers.
