# Investigate a failed report

A report did not arrive. You have task ID `report-042`. Find the service that
handled it, check what the worker recorded and decide whether to retry.

The screenshots show the [Studio 1.16.0 release](https://github.com/Relayna/relayna-studio/releases/tag/studio-v1.16.0)
at `f6add6a` with **synthetic data**. Select an image for the full-size view.
If you already have a connected instance, substitute your own approved
environment and IDs. An active readonly member can follow the investigation.
Registration, live checks and recovery require administrator access.

## Run the local tour

From the root of this documentation checkout, use Make, Node.js 24.22.1
and npm. The helper is included with these docs. The 1.16.0 tag alone
contains the UI but predates the helper.

```bash
make -C apps/studio sync
make -C apps/studio build
node scripts/studio-docs-tour.mjs
```

Expect the terminal to print `Synthetic Studio tour (GET only)`. Open
`http://127.0.0.1:22173/services` and select **demo** under **Environment**.
Leave the terminal running. If port 22173 is occupied, stop your earlier tour
or wait until the port is free. If the build is missing, check `node --version`
and complete the build before starting the helper.

This is the built React app with a fixture administrator. Only the reads in
this walkthrough are provided. The event stream is local and idle. Filters
use exact fixture values. Other API routes can report “Outside the documentation
tour.” Writes return 405, including sign-out. Never enter real data. Close the
tab and press Ctrl+C in the terminal to finish.

## Register a service

Open **Services** and check for an existing ID and base URL before creating a
second record. A service is an API that Studio can query. A registry entry
tells Studio where to find it.

[![Services in demo showing Reports API registered, runtime health unknown and the New Service button](assets/images/studio/v1.16.0/registry.png)](assets/images/studio/v1.16.0/registry.png)

*Reports API is already registered. The zero unreachable count is inconclusive
because this service has unknown runtime health.*

### Rehearse an unsaved draft

Choose **New Service**. For the local tour, enter `invoices-api`, `Invoices API`,
`https://invoices.example.test`, `demo` and `synthetic, reports` in order.
Leave **Auth mode** at `internal_network`. Review the three optional provider
sections and choose **Close**. Continue with the existing Reports API.

[![Register Service draft with ID, name, base URL, environment, tags, auth mode and three collapsed telemetry sections](assets/images/studio/v1.16.0/draft.png)](assets/images/studio/v1.16.0/draft.png)

*The example address is a placeholder. Opening the form and filling in fields
does not register or deploy an API.*

### Connect a real service

Use a [connected Studio](getting-started.md) or the
[disposable registration exercise](getting-started.md#optional-local-registration-check). In the local tour,
[skip to search](#find-one-task).

1. Ask the service owner for the stable service ID, environment, access mode,
   backend-reachable base URL and a recent known task ID. Check the service's
   [SDK integration](https://github.com/Relayna/relayna-sdk/blob/main/docs/getting-started.md).
   From an authorized shell with the backend's network access, set
   `SERVICE_BASE_URL` to the approved base without credentials, query or fragment.
   For an internal service exposing discovery without extra headers, run the
   following read from any directory.

    ```bash
    curl -fsS -i --max-time 5 "${SERVICE_BASE_URL:?Set the approved URL}/relayna/capabilities"
    ```

    Expect HTTP 200 and a JSON capability document. Compare `supported_routes` with the
    reads and actions you need. Stop on an unexpected identity, redirect,
    authorization error or failed connection. A shell request alone cannot
    validate [Studio's outbound URL policy](studio-backend.md#service-registration-and-backend-expectations).

2. In **Services → New Service**, use the actual values. The ID is immutable.
   Auth mode describes access. Keep secrets out of every URL. Leave optional
   providers disabled unless configured. For shared connections, use
   **Service setup → Observability Profiles** and select a
   [profile for the same environment](studio-observability-profiles.md).
3. Choose **Register Service** once and verify the row. If the response is
   lost, reload the registry before submitting again. Select **View**, then
   **Refresh** and **Run Health Check**. Check reachability, capabilities,
   worker evidence and observation timestamps independently.
4. Choose **Open Integration Doctor**. Stored evidence is available first.
   Administrators can enter a known recent task ID and choose **Run integration
   check**. This samples the event feed and configured Loki within the
   [Doctor's limits](studio-backend.md#integration-doctor-and-studio-health).
   An empty sample does not establish healthy ingestion.

## Find one task

1. Confirm **Environment → demo**. On a phone use the current section button
   to open navigation. Enter `report-042` in **Find task** and press Enter.
2. Expect one **Reports API** match. Compare the service ID `reports-api`,
   task ID `report-042`, correlation ID `batch-17` and stage `render`.
   A correlation can span multiple tasks. Always pair the task with its service.
3. Choose **Open Task Detail** on that result.

[![Task Search in demo with report-042, correlation batch-17, render stage and Open Task Detail](assets/images/studio/v1.16.0/search.png)](assets/images/studio/v1.16.0/search.png)

*The DLQ status points to a dead-letter queue. Search identifies the task.
The detail page supplies the failure summary.*

**No match on a connected instance?** Check the registry loaded, clear old
filters, confirm the environment and try the exact ID. **More filters** adds
correlation, stage, status and local time bounds. Check the displayed time zone,
retention and any service read errors. A partial search or a Loki fallback
alone cannot establish whether the worker ran.

## Read the timeline

Stay on **Overview** in Task Detail. Read the failure summary before changing
the telemetry window. Scroll to **Task Timeline** and **Task Metadata**.
Use **Reload Timeline** if the stream has disconnected or the evidence is old.

[![Dark Task Timeline with queued, running and DLQ events alongside the service, task and correlation IDs](assets/images/studio/v1.16.0/timeline.png)](assets/images/studio/v1.16.0/timeline.png)

*At 09:00:00 UTC the API recorded queued. The worker reported running four
seconds later and DLQ at 09:00:08. These are three status events across eight
seconds. They do not tell you how many calls reached the file service.*

[![Mobile Task Detail in dark mode showing report-042, DLQ and the renderer timeout](assets/images/studio/v1.16.0/mobile.png)](assets/images/studio/v1.16.0/mobile.png)

*On a phone the failure summary appears above telemetry controls. Scroll down
for the timeline. The task and correlation IDs stay together.*

The fixture uses Studio-ingested events. When the service advertises
`spooltail.task_history.v1`, Studio shows retained [Spooltail](https://github.com/Relayna/relayna-spooltail)
history instead. Reload to check for new events. If the history changed during
replay, reload before drawing conclusions. For [portable services](studio-frontend.md#portable-services),
`relayna.task_history.v1` selects the same task-scoped timeline for Spooltail
and RabbitMQ + Redis. Check the mode and backend beside the task ID.

On a connected instance, use **Task lifetime** in the shared window and examine
the available sources. **Open Graph** shows reported execution steps. **Trace
path** can link recorded spans to activity. **Task Logs** uses the configured
log source. In [Monitor → Investigation](studio-frontend.md#service-and-task-monitoring-workspaces),
select an event to center logs and resource charts on the same 30 seconds
either side. Pod CPU and memory may include other work. Missing providers,
gaps or out-of-order records are reasons to seek more evidence.

### Inspect an interactive task

On a connected service that records interactions, open **Task Detail → Overview**.
The **Interaction Timeline** below the task summary shows the newest status
first. Choose **Reload** at the top of Task Detail to refresh the history.
The static report in this tour has no interactions.

For example, a translation worker might ask “Which bank?” at revision 0.
If it rejects a stale answer, the reason appears next to **Rejected** and
the same question can remain **Active**. Look for **Applied** and the revision
reported by the worker. A submission receipt alone does not confirm a change.
An approval request can follow with a new question ID.

Respond in the client that started the task unless an administrator has
[delegated task controls](studio-frontend.md#decide-or-cancel-a-task). Check the question ID, deadline and revision before
responding. If the request is closed, expired or unclear, reload and check the
originating client. For a follow-up task, use the parent link to inspect the
earlier run when its registered service is known in the selected environment.

### Compare published content

In **Services**, look for **Conversational** beside the provider name or
**Conversation v1** on a legacy registration. Open the service to check what
it advertises, then use **Task Search** to open a task. The registry may only
have the feature flag. The task's recorded events show what actually happened.

In **Interaction Timeline**, **Revision** counts changes to the interaction
state. **Content** identifies a published version of this task's output. A
worker can reply to a question without changing either number. Match **Reply
to** with the interaction ID. **Partial output** shows the latest retained
update for an unfinished revision. Reload to check for a newer update.

Open **Compare content revisions** and choose any two retained versions.
If content 3 restored content 1, Studio selects 1 and 3 by default. Choose 2
under **From** to see what the restore replaced. **Lineage** follows the
reported parents of each selection. For example, `1 → 3` skips version 2.
If an ancestor is unavailable, Studio stops tracing that branch there.
Deletions and additions highlight changed words. For large edits, a notice
identifies a single highlight spanning the first through the last difference.
Use **View content revision** when only one version is available. Follow the
parent task link to inspect a different run.

Use **Version usage** to see which model rendered each published version,
how long the render took, how many segments it reused and any reported
token counts and cost estimate. A zero means the service reported zero.
An unavailable field means the evidence is missing, invalid or inconsistent.
**Gateway** covers retained requests for the entire task. Keep these figures
separate because they may include some of the same work.

## Compare the two failure records

**Indexed message.** In a connected instance, open the service and choose
**DLQ Explorer → Indexed Mode**. Filter by task ID and choose **Apply Filters**.
For the local tour open this prefiltered browser route directly.

```text
http://127.0.0.1:22173/services/reports-api/dlq?task_id=report-042&environment=demo
```

[![DLQ Explorer showing indexed message dlq-042 from reports.render, retry two of two, with Broker Mode unavailable](assets/images/studio/v1.16.0/dlq.png)](assets/images/studio/v1.16.0/dlq.png)

*The index recorded two retries and a dead letter in `reports.dlq`. It cannot
prove the message is still on the broker. **Broker Mode** requires
`broker.dlq.messages` and only inspects live messages.*

**Failure snapshot.** Open **Failed Tasks**, enter `report-042` in **Task id**,
keep **Unreviewed** and choose **Apply Filters → View**. If someone has already
reviewed a failure, change **Investigation status** to **All**. Check the
failure ID, queue, error, captured logs and retry status. Treat payloads,
exports and copied logs as sensitive.

[![Failure Detail beside the selected TimeoutError, with reports.render as target queue and Retry disabled](assets/images/studio/v1.16.0/failure.png)](assets/images/studio/v1.16.0/failure.png)

*Failure `failure-042` records a renderer timeout. The source file may have
arrived later. The snapshot ID differs from both `dlq-042` and `report-042`.*

## Decide whether to retry

**Stop here in the demo.** The service advertises `failed_tasks.investigate`
but omits `failed_tasks.retry`. Even Demo Admin cannot retry. Marking a
failure investigated changes its review state only. Nothing was replayed.

For a real incident, first confirm the dependency recovered, the intended
payload is retained and the owner can rule out duplicate effects. Check for
prior retries and active or stopped recovery plans. A timeout leaves the
outcome of a downstream call uncertain. **If uncertain, stop and reconcile
with the service owner.** Share only approved, redacted evidence, including
environment, service, task, failure ID, time range and last known state.

| Situation | Authorized next step |
| --- | --- |
| Readonly member or unsupported action | Hand the evidence to the administrator or service owner. Do not bypass disabled controls. |
| One eligible failure with retry support | An administrator can check **Target queue**, leave the override blank to reuse the payload, enter a note and review the **Retry** confirmation. Cancel if anything differs. A JSON override replaces the payload. |
| Several failures on one service | Use **Include in recovery plan → Prepare recovery**. [Preview eligibility](studio-recovery-center.md#recover-a-cohort), review the exact IDs and queues, save, then separately authorize a small batch. Saving alone dispatches nothing. |
| Unclear receipt or no fresh terminal event | Avoid a second request. Reconcile the receipt, timestamps and task history. Check the [report states](studio-recovery-center.md#read-the-report). |

Follow the returned recovery task within the same service. An accepted request
still needs fresh terminal evidence. When IDs are reused, older failures can
remain visible. Check the resulting business effect separately before closing
the incident.

## Capture record

Captured 2026-12-13 from the production build of `apps/studio` at
`studio-v1.16.0` (`f6add6a`, also main at capture), using Node 24.22.1 and
the local helper above. No newer runtime behavior is assumed. Desktop
captures use widths of 1280 and 1440 CSS pixels. The mobile viewport is
390 × 844. The timeline and mobile captures use the built-in dark toggle.
The browser displayed Asia/Bangkok time (UTC+7). No Entra account, external
provider, worker, live broker or production backend participated.
