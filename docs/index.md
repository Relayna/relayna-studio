# Relayna Studio

A task stopped after a timeout. Did the worker run? Which service owns the
failure? Can an operator safely retry it? Use Studio to follow a task from its
first recorded event to the evidence behind a recovery decision.

**[Try the illustrated tour](operator-tour.md)** · [Start Studio](getting-started.md) · [Upgrade to 1.18.1](releases.md#upgrading-to-studio-1181)

[![Task Search showing one Reports API match for report-042 in the demo environment with DLQ status](assets/images/studio/v1.16.0/search.png)](assets/images/studio/v1.16.0/search.png)

*Studio [1.16.0](https://github.com/Relayna/relayna-studio/releases/tag/studio-v1.16.0),
revision `f6add6a`. In this local fixture the render stage reached a
dead-letter queue (DLQ). Open the matching service and task to investigate.*

## Choose a starting point

| I need to… | First step | What to establish |
| --- | --- | --- |
| Explore without credentials | [Run the local tour](operator-tour.md#run-the-local-tour) | Reproduce one failure using a read-only fixture. |
| Set up a team | [Start Studio](getting-started.md) and [configure access](studio-entra-auth.md) | Verify database readiness, same-origin routing and an active member. |
| Connect a service | [Register a service](operator-tour.md#register-a-service) and [configure telemetry](studio-observability-profiles.md) | Verify the target, advertised routes and latest observation. |
| Investigate a task | [Find one task](operator-tour.md#find-one-task) and [read the timeline](operator-tour.md#read-the-timeline) | Match service, task and correlation IDs across available sources. |
| Follow a Bridge task | [Configure protected reads](studio-backend.md#read-a-protected-bridge-service) and [open Task Detail](studio-frontend.md#follow-a-bridge-task) | Check reported job progress, streaming text and the final result. |
| Decide or cancel a task | [Delegate actions](studio-backend.md#delegate-portable-task-actions) and [review the confirmation](studio-frontend.md#decide-or-cancel-a-task) | Verify administrator access, the current task state and the worker's response. |
| Check an approval | [Inspect an interactive task](operator-tour.md#inspect-an-interactive-task) | Match the question and response to the worker's disposition. |
| Review a changed answer | [Compare published content](operator-tour.md#compare-published-content) | Trace a restore and check usage for each version. |
| Integrate a portable service | [Discovery and history](studio-backend.md#portable-service-discovery-and-history) | Check flags, supported routes and pagination on either backend. |
| Triage multiple failures | [Incident Inbox](studio-frontend.md#incident-inbox) and [Recovery Center](studio-recovery-center.md) | Assign investigation work, then separately review exact failures for retry. |
| Check a quiet service | [Integration Doctor](studio-backend.md#integration-doctor-and-studio-health) and [Queue & Worker Cockpit](studio-backend.md#queue-worker-cockpit-reads) | Distinguish empty, stale, missing and unavailable evidence. |
| Operate the stack | [Persistence](studio-persistence.md), [AKS observability](aks-observability.md), [reliability goals](studio-reliability.md) and [load testing](studio-load-testing.md) | Check retention, coverage and authorization before changing load or alert delivery. |

## Follow a read through Studio

The [frontend](studio-frontend.md) calls the [backend](studio-backend.md) at
`/studio/*` on the same origin. The backend checks access, reads retained
records and queries the registered service or configured provider. A search
match can survive a service outage. A missing live read leaves that part of
the investigation unresolved.

For a code change, start at the
[API client](https://github.com/Relayna/relayna-studio/blob/main/apps/studio/src/api.ts)
and follow the matching route through the
[backend](https://github.com/Relayna/relayna-studio/tree/main/studio/backend/src/relayna_studio).
Check the [contributor guide](https://github.com/Relayna/relayna-studio/blob/main/CONTRIBUTING.md)
before running integration tests.

## Cross component boundaries

- [SDK](https://github.com/Relayna/relayna-sdk) owns service integration and worker reporting. [Protocol](https://github.com/Relayna/relayna-protocol) defines shared contracts.
- [Gateway](https://github.com/Relayna/relayna-gateway) governs task and model access. [Spooltail](https://github.com/Relayna/relayna-spooltail) owns durable delivery and replayable events. [Cell](https://github.com/Relayna/relayna-cell) provides isolated execution.
- [Relayna](https://github.com/Relayna/relayna) maps the ecosystem. [Deploy](https://github.com/Relayna/relayna-deploy) and [Examples](https://github.com/Relayna/relayna-examples) cover running the components together.
