# Studio Frontend

This guide covers the Studio single-page application under `apps/studio/` and
how it is wired to the Studio backend in development and production.

For the illustrated **1.16.0** walkthrough, [investigate a failed report](operator-tour.md).
If you need to operate the backend or understand `/studio/*` endpoints first,
see [Studio Backend](studio-backend.md).

## Visual identity

Studio uses the Natural Connection / Mulberry & Linen identity from
`@relayna/design-system` 0.4.0: the supplied Slim Leaf lockup and self-hosted
official Manrope 4.505 variable font (upright, weights 200–800), with the
refreshed Manrope-outlined Studio lockup.
Studio starts in the light Linen/Mulberry theme. Use the moon button to switch
to dark Ink/Blossom, or the sun button to return to light. The toggle is available
in the authenticated toolbar, with a keyboard-accessible label and
visible focus. Your choice is saved in browser storage as `relayna.studio.theme`
and synchronized across tabs. If browser storage is blocked, switching still
works for the current page. A browser without a saved choice starts in light
mode regardless of system appearance. Sign-in, session loading, authorization
errors, pending and blocked access always use light mode. These screens leave
the saved workspace preference intact; it returns when an active session opens.
Logos, browser colors, and Chamber follow the selected palette. Success,
warning, error, info, and unknown states retain their own functional tones and
visible status labels. The current design system assigns
Manrope to code and log roles too; whitespace is preserved, numeric figures are
tabular, and tables supply structural column alignment.

### Shared interface patterns

Studio matches Gateway's visual emphasis with a flat canvas, surface-colored
controls, muted secondary copy, medium control text, and semibold headings.
Panel elevation uses the shared rest shadow; header and action controls avoid
extra resting shadows or decorative gradients. The approved color anchors and
functional status colors are unchanged. Studio and documentation use the exact
Manrope exports, following the owner's typeface selection. Body text uses 400,
controls 500 and headings 600; normal tracking and unsynthesized styles retain
the supplied font forms. No italic face is supplied. Other scripts fall back to
system fonts, and loading text stays readable with `font-display: swap`. ANSI log colors adapt to
the selected log surface; normal and bright color variants retain readable
foregrounds in either theme.

The portable assets are checked into `src/assets/brand/` and `public/favicon.ico`;
no local package path or external font service is required. Manrope's SIL OFL 1.1
license ships with the font snapshot and in the production frontend at
`fonts/OFL.txt`. See
[brand asset provenance](assets/brand/README.md) for source and usage notes.

## Role In The Architecture

The frontend is a React SPA. It does not talk directly to registered Relayna
services.

Its contract is:

- browser talks to the frontend origin
- frontend fetches `/studio/*`
- backend federates calls to registered Relayna services

The application first inspects the backend Studio session. Signed-out,
pending, blocked, expired, and authorization-error states are rendered before
the operational pages. Active readonly members see data pages without mutation
controls; active administrators also see Access management and write controls.

That boundary keeps service discovery, normalization, and error handling in the
backend instead of in the browser.

## Studio Operator Tour

Use the [1.16.0 tour](operator-tour.md) for current navigation, registration,
search and failure evidence. The remaining 1.11.0 illustrations in this
reference show earlier layouts and Portico typography. See the
[historical capture record](assets/images/studio/v1.11.0/README.md).
Use addresses reachable from your Studio backend in place of example hosts.

The toolbar keeps **Environment**, **Find task** and
account controls together. On desktop, collapse the sidebar to give the
workspace more room. At 960 px and below, the navigation button shows the
current section. Open it to choose another destination. Escape closes the
menu and restores focus. Keyboard users can choose **Skip to workspace**
at the start of the page.

| Control | What it does |
| --- | --- |
| Relayna mark and name | Returns to the operational overview. |
| **Overview** | Shows service health. The badge counts degraded, stale and unreachable services in scope. |
| **Services** | Opens registry status, service search, registration, and editing. |
| **Task Search** | Opens indexed cross-service task search. |
| **Failed Tasks** | Opens terminal failures for review. |
| **Incident Inbox** | Groups terminal failures into triage cohorts with durable ownership and lifecycle history. |
| **Environment** | Scopes service and task views. `All environments` removes the scope. |
| **Find task** | Accepts a task ID and sends it to Task Search in the selected environment. |
| Magnifying-glass button | Runs the global task-ID search. |
| Moon / sun | Switches between light and dark appearance; the browser remembers your choice. |
| **Access** | Admin-only member approval, role assignment, and blocking. |
| User/role badge | Shows the current member and role; **Sign out** revokes only the local Studio session. |

Frontend role visibility is a usability control, not the security boundary.
The backend independently enforces the same policy and requires the current
session's CSRF token for unsafe calls.

When the initial registry read fails, Overview withholds service counts and
offers **Retry registry**. A later refresh failure keeps the last successful
snapshot and shows its timestamp. Environment-scoped Task Search and Failed
Tasks require an initial registry snapshot before they can enumerate services.

## Register A Service Step By Step

Before you start, confirm these facts:

1. The service exposes the Relayna capability and operational routes expected
   by the SDK version in use.
2. The **Studio backend**, not only your browser, can resolve and connect to the
   service base URL.
3. `RELAYNA_STUDIO_CAPABILITY_REFRESH_ALLOWED_HOSTS` or
   `RELAYNA_STUDIO_CAPABILITY_REFRESH_ALLOWED_NETWORKS` permits the target.
4. Any Loki, Prometheus, or Tempo URL is also reachable and allowed from the
   backend network.

### Step 1: Open the registry

Choose **Services**. Review **Registry Overview** and the registered-services
table before creating a duplicate. Use **Service Search** when the registry is
large. **More filters** reveals the environment, registry, runtime health
and tag fields. Open **Service setup** to export the Gateway catalog or,
as an administrator, manage shared observability profiles. The page loads
profiles when an administrator opens setup or the registration editor.
A dash in a health count means the registry has yet to return a snapshot.

[![Services in demo with Reports API registered and runtime health unknown](assets/images/studio/v1.16.0/registry.png)](assets/images/studio/v1.16.0/registry.png)

Registry and runtime health are deliberately separate:

- **Registry** describes the Studio record: `healthy`, `registered`,
  `unavailable`, or `disabled`.
- **Runtime Health** summarizes reachability, capabilities, observations, and
  worker heartbeat freshness: `healthy`, `degraded`, `stale`, `unreachable`,
  `disabled`, or `unknown`.

### Step 2: Start a new draft

Choose **New Service**. Studio opens a registration form without changing the
registry. **Close** abandons the visible draft; **Register Service** is the only
action that creates the record.

[![Unsaved Invoices API registration draft with optional provider sections](assets/images/studio/v1.16.0/draft.png)](assets/images/studio/v1.16.0/draft.png)

Enter the core fields:

| Field | Required | Guidance |
| --- | --- | --- |
| **Service id** | Yes | Stable, URL-safe identity such as `payments-api`. It cannot be changed after registration. |
| **Name** | Yes | Operator-facing label such as `Payments API`. |
| **Base URL** | Yes | `http` or `https` origin reachable from Studio backend. Do not include credentials, query strings, or fragments. |
| **Environment** | Yes | Stable scope such as `dev`, `staging`, or `prod`. |
| **Tags** | No | Comma-separated search labels such as `core, checkout`. |
| **Auth mode** | Yes | Descriptive access mode. The common internal deployment value is `internal_network`. |

For Docker Desktop, a service running on the host commonly uses a base URL such
as `http://host.docker.internal:9100`. In Kubernetes, prefer a namespace-aware
service DNS name such as `http://payments-api.payments.svc.cluster.local:8000`.

### Step 3: Configure logs, metrics, and traces

The three configuration groups are optional and default to **Disabled**. Open a
group and select its provider only when Studio should query that system for the
service. Provider credentials remain a deployment/backend concern and should
not be placed in these URL fields.

![Studio 1.11.0 expanded Loki log registration configuration](assets/images/studio/v1.11.0/service-registration-observability.png)

#### Loki log configuration

| Field | Purpose |
| --- | --- |
| **Log provider** | `Disabled` or `Loki`. |
| **Log base URL** | Backend-reachable Loki origin. |
| **Loki tenant id** | Optional `X-Scope-OrgID` value. |
| **Service label key/value** | Primary stream selector, for example `service=payments-api`. |
| **App label key** | Label used to identify the application/workload. |
| **Additional selector labels** | Comma-separated `key=value` restrictions such as `namespace=prod`. |
| **Log pod label** | Loki label containing the pod or Alloy instance identity. |
| **Log pod match** | `Exact` for a literal pod value or `Regex` for rendered templates. |
| **Log pod value template** | Usually `{pod}`; an Alloy example is `{namespace}/{pod}:.*`. |
| **Task id / correlation id / level label** | Structured labels used when present. |
| **Task match mode** | `label`, `contains`, `regex`, or `structured_metadata`. |
| **Task match template** | Template rendered with `{task_id}` for contains/regex matching. |

#### Prometheus metrics configuration

| Field | Purpose |
| --- | --- |
| **Metrics provider** | `Disabled` or `Prometheus`. |
| **Prometheus base URL** | Backend-reachable Prometheus origin. |
| **Namespace** | Kubernetes namespace used in service and task metric queries. |
| **Prometheus selector key/value** | Main workload selector. |
| **Additional selector labels** | Extra comma-separated `key=value` restrictions. |
| **Relayna runtime service label** | Service value used by aggregate Relayna runtime charts. |
| **Namespace / pod / container label** | Prometheus label names used for Kubernetes series. |
| **Step seconds** | Query resolution. Lower values increase returned samples and backend load. |
| **Task padding seconds** | Time added before and after a task window for task charts. |

#### Tempo trace configuration

| Field | Purpose |
| --- | --- |
| **Trace provider** | `Disabled` or `Tempo`. |
| **Tempo base URL** | Backend-reachable Tempo origin. |
| **Public Tempo URL** | Optional operator-browser URL used for outbound links. |
| **Tenant ID** | Optional Tempo tenant header value. |
| **Query path** | Trace lookup template, normally `/api/traces/{trace_id}`. |

### Step 4: Register and verify

Choose **Register Service**. After the record appears:

1. Confirm its environment, status, runtime health, and base URL in the table.
2. Choose **View** to open the service detail page.
3. Choose **Run Health Check**, then **Refresh**, and inspect any reachability or
   capability errors.
4. Open **Topology**, **DLQ Explorer**, activity, logs, metrics, and pods as
   applicable to the service.
5. If Gateway Admin consumes Studio records, use **Open Export** to inspect the
   generated `/studio/gateway/services` catalog.

Do not mark a service `healthy` based only on the registry chip. Runtime health
must also show the expected reachability and freshness for the deployment.

## Complete UI Control Reference

This section explains the visible buttons, filters, status actions, and page
configuration controls. Disabled buttons indicate that the capability or
required selection is unavailable.

### Service and task monitoring workspaces

![Studio 1.11.0 desktop Task explorer with a full-height task list](assets/images/studio/v1.11.0/monitor-explorer-light.png)

The task list and log reader share the available desktop height. The same
workspace follows the selected dark palette:

![Studio 1.11.0 dark Task explorer and readable colored logs](assets/images/studio/v1.11.0/monitor-explorer-dark.png)

On mobile the list remains bounded above the reader:

![Studio 1.11.0 mobile Task explorer](assets/images/studio/v1.11.0/monitor-mobile.png)


Service detail keeps **Overview** for existing health, metrics, pods, activity,
and log controls. **Configure** opens service details and configuration. Task
detail keeps **Overview** for status, execution, traces, and related evidence.
Both have **Monitor**, and their existing log panels link to the full workspace.

Monitor has three dedicated layout buttons:

| Layout | Use |
| --- | --- |
| **Task explorer** | Page through service tasks beside the log reader. Search uses an exact task ID and an optional status filter. Pages contain at most 50 tasks. |
| **Logs focus** | Give the log reader the full width. |
| **Investigation** | Inspect the selected task's event timeline beside its logs, with pod CPU and memory side by side below (stacked on narrow screens). Selecting an event sets logs and both resource charts to the same ±30-second window. **Reset window** restores the chosen time window. |

Layout switches preserve the selected task, log filters, time window, expanded
log details, and reader scroll position. Paging the task list preserves the
selected task even when it is on another page. **Scope** chooses the selected
task or the entire service; service logs can include traffic from other tasks.
The timeline and resource charts require selected-task scope.

The reader supports keyword, level, and source filters, task lifetime, rolling
15-minute/one-hour/24-hour windows, and custom bounds. Custom values use the
browser's local timezone and must form a valid range. Task lifetime includes
two minutes of context on each side; active tasks extend through the current
time. Matching logs are bounded to the latest 200 entries and displayed oldest
first. **Wrap** makes long messages readable, and a row with structured details
opens a separate inspector with **Copy message** and **Close**.

**Refresh** fetches new evidence. **Auto-refresh** polls every five seconds while
the page is visible, waits for pending reads, and becomes **Pause** when active.
Failed refreshes retain the last evidence and show an error with its fetch time.
New results preserve reader position and offer **Jump to latest**. CPU values
are shown in cores and memory in MiB (converted from bytes); shared worker
resource measurements do not establish a task's individual
resource use. Missing providers and empty windows have explicit messages.

**Expand** opens a focused workspace; Escape exits and restores keyboard focus.
The task list fills the remaining sidebar height in desktop Task explorer,
including expanded mode, and scrolls independently so the last task stays
reachable. On narrow screens it stays bounded above the log reader.

The pane-width slider applies to desktop split layouts (20–40%). Narrow screens
stack the list or timeline above logs, wrap controls, and show source names
inside each log message. The global header scrolls away to leave room for logs.

Existing service/task URLs still open Overview. `view=monitor` opens Monitor;
`layout=explorer`, `logs`, or `investigation` selects its layout. Task selection,
scope, filters, window bounds, and selected event are reflected in optional
`monitor_*` query parameters. The browser remembers layout, pane width, wrapping,
and refresh preference in `studio:monitor-preferences`; unavailable or malformed
storage falls back to defaults. No service configuration or backend schema
change is required. See [UI verification evidence](https://github.com/Relayna/relayna-studio/blob/main/docs/qa/studio-monitor-workspace/README.md).

### Overview

| Control | Effect |
| --- | --- |
| **Investigate failed tasks** | Opens the global failed-task registry. |
| **Manage registry** | Opens Services. |
| **Open service** | Opens the selected incident's service detail. |

### Services and registration

| Control | Effect |
| --- | --- |
| **Reload List** | Reloads registry records and their latest summarized health. |
| **Open Export** | Opens the Gateway import JSON catalog. It does not import or mutate Gateway. |
| **Keyword / Environment / Registry / Runtime Health / Tag** | Narrow service search by the corresponding indexed fields. |
| **Search Services** | Runs the service search. |
| **Clear** | Restores all service-search defaults. |
| **New Service** | Opens a blank registration draft. |
| **View** | Opens service detail. |
| **Edit** | Opens the service editor populated from the selected record. |
| **New Draft** | Leaves edit mode and starts a blank record. |
| **Close** | Closes the editor without submitting. |
| **Register Service** | Creates the record. |
| **Save Service** | Updates mutable fields on an existing record. |
| **Open Detail Page** | Opens detail for the record currently being edited. |
| **Delete Service** | Opens typed confirmation and permanently removes the registry record. It does not delete the deployed service. |

### Service detail

![Studio 1.11.0 service detail controls and operational panels](assets/images/studio/v1.11.0/service-detail.png)

| Control | Effect |
| --- | --- |
| **Back to Services** | Returns to registry search/list. |
| **Topology** | Opens the service workflow topology. |
| **DLQ Explorer** | Opens indexed or broker-backed DLQ inspection. |
| **Task Search** | Opens Task Search pre-scoped to the service. |
| **Refresh** | Refreshes the registered service's capabilities/metadata. |
| **Run Health Check** | Requests an immediate Studio health evaluation. |
| **Enable** | Sets registry status to `registered`. |
| **Mark Unavailable** | Marks the service unavailable after confirmation. |
| **Disable** | Disables Studio operations for the service after confirmation. |
| **Delete** | Permanently removes the registry record after typed confirmation. |
| **Reload Metrics / Reload Charts** | Requeries aggregate or selected-pod Prometheus data. |
| **Reload Pods** | Refreshes pods matched by metrics configuration. |
| **Select All Pods / Deselect All Pods** | Applies an explicit pod selection to logs and pod metric charts. |
| Pod chip | Toggles one pod in the current selection. |
| **Reload Activity** | Reloads retained events; live events also arrive over SSE. |
| **Reload Logs** | Reruns the current Loki service-log query. |
| Task ID in activity | Opens task detail. |

### Task Search

[![Task Search result for report-042 in demo](assets/images/studio/v1.16.0/search.png)](assets/images/studio/v1.16.0/search.png)

Use the environment selector and filter by task ID or service ID.
**More filters** adds correlation ID, status, stage and time range.
The count beside it includes criteria that remain set when collapsed. Enter dates in the browser's local time zone.
For example, 17:00 in Bangkok corresponds to 10:00 UTC on the same day.
**Search** converts the range to absolute timestamps for the URL and API.
Older links and saved searches with no offset use the viewer's local time.
**Clear** resets the filters within the selected environment. **Open Task
Detail** opens the canonical service/task route. **Load Next Page** follows the
returned cursor without discarding current filters. **Back to Service** appears
when search was opened from a service.

### Task detail

Check the status, task identity and failure summary first. The shared
telemetry window and the cross-service lookup appear below that evidence.

| Control | Effect |
| --- | --- |
| **Back to Service** | Returns to the task's registered service. |
| **Reload** | Reloads canonical task status/history data. |
| **Open Graph / Hide Graph** | Lazily loads or hides the execution graph. |
| **Reload Timeline** | Reloads retained task events. |
| **Reload Trace** | Rebuilds the trace-path view from Tempo and correlated evidence. |
| **Filter Logs** | Applies the selected trace/span identifier to task logs. |
| **View Span** | Opens details for a selected trace span. |
| **Reload Logs** | Reruns the task-window Loki query. |
| Metrics reload action | Reruns the task Kubernetes metrics query. |
| **Close** | Closes the selected span detail. |

### Incident Inbox

Choose **Incident Inbox** in navigation or **Open Incident Inbox** on Overview.
The largest observed failure cohort appears first. Environment scopes the
backend query; status defaults to open and acknowledged incidents. Cohort pages
contain at most 100 incidents. The observed-failure total covers the entire
bounded scan, including resolved groups; it is not the sum of the visible page
or the current status filter.

Grouping uses environment, service, queue, stage when available, exception
type, and a versioned normalized error signature. Numeric values, UUIDs,
hexadecimal identifiers, and repeated whitespace normalize deterministically.
Missing messages stay separate by failure ID. These cohorts are triage aids,
not proof of a shared root cause. Inspect raw representative messages before
deciding whether failures belong together.

Each scan reads up to 20 pages of 50 failures per enabled service. **Service
coverage** reports complete, truncated, and unavailable sources. Counts in an
incomplete scan are lower bounds on available retained evidence; a source
failure never becomes a clean empty state. A complete scan covers enabled
services that responded, subject to their retention and concurrent changes;
it does not establish a lifetime failure count. First/last seen and the recent
versus preceding one-hour buckets refer to this scan. Missing timestamps and
task IDs are disclosed. The list and selected detail are independent live
reads, so their counts can differ when evidence changes.

Open a cohort to inspect its representative failures, distinct affected tasks,
service health, and history. **Investigate task** opens the existing task Monitor
in Investigation layout. Records with no canonical task ID have no investigation
link. **Refresh evidence** repeats the scan. A failed list refresh retains the
previous result with a stale-data notice. If evidence expires, is removed, or
becomes unreachable, the incident retains its owner/status/history and shows
zero *observed* matching failures with an explicit notice.

Administrators can set a person or team as **Owner**, select **Acknowledged**,
**Resolved**, or **Open**, add a note, and choose **Save incident**. Clearing owner
unassigns it. Resolution never retries/clears upstream tasks, and new matching
failures do not automatically reopen it. Readonly members can inspect evidence
and history but cannot mutate incident state. Stale revisions return a conflict;
refresh and review the current state before retrying.

Select a proper subset of the observed **Affected failures** and choose **Split
selected failures** to move those exact records into a new, unassigned open
incident. Future failures continue their automatic grouping. **Merge into**
offers other cohorts on the current inbox page in the same environment/service.
The target keeps its owner/status; future source matches also join it. Source
history remains accessible through history links. Manual groups show their
grouping anchor and can contain different queues/signatures. Splitting individual
records is the available correction after an overly broad merge; there is no
automatic unmerge. Confirmation precedes both corrections.

The selected incident is deep-linked as `/incidents?incident=<id>` with optional
`environment` and `status`. History shows the latest 100 changes; full history
remains durable in PostgreSQL and the operator audit log. Incident persistence
requires the [Incident Inbox schema migration](studio-persistence.md#incident-inbox-state).

### Failed Tasks

Start with service ID, task ID and investigation status. **More filters**
reveals the queue, DLQ, error type, status, worker and page size. **View**
highlights a failure and focuses its detail beside the list, or above the
results at narrow widths. Check the service, task and failure IDs before
taking action. Use **Close** or Escape in the detail to return focus to
the selected row.

Administrators can select up to 20 failures for review or up to 200 from a
single service for a recovery plan. The corresponding bulk action appears
once a row is checked. Email settings are below the results.

[![TimeoutError evidence with Retry disabled](assets/images/studio/v1.16.0/failure.png)](assets/images/studio/v1.16.0/failure.png)

| Control | Effect |
| --- | --- |
| Email notification fields | Enable or disable email and set the batch wait interval. |
| **Save Wait** | Saves the notification retry/wait configuration. |
| Failure filters | Narrow results within the selected environment. |
| **Apply Filters** | Closes the earlier detail and reloads the list. Select a current failure before taking an action. |
| **View** | Opens the failure payload and operator actions. |
| **Load Next Page** | Follows the failure cursor. |
| **Close** | Closes failure detail. |
| **Copy Payload / Copy Error** | Copies the complete payload or error-focused subset. |
| **Download JSON** | Downloads a diagnostic JSON file. |
| **Mark Investigated / Mark Unreviewed** | Changes the operator-review state. |
| **Retry** | Requests replay and shows the returned retry task information. |
| **Delete** | Permanently removes the failed-task/DLQ record after confirmation. |

### Workflow Topology

![Studio 1.11.0 workflow topology](assets/images/studio/v1.11.0/topology.png)

**Back to Service** returns to service detail. **Reload** fetches the topology
again. Nodes, routes, stages, fan-in policy, and entry routes are read-only in
Studio; change the service's SDK topology declaration to change this view.

### DLQ Explorer

[![Indexed DLQ message with Broker Mode unavailable](assets/images/studio/v1.16.0/dlq.png)](assets/images/studio/v1.16.0/dlq.png)

| Control | Effect |
| --- | --- |
| **Back to Service** | Returns to service detail. |
| **Indexed Mode** | Reads Relayna's indexed DLQ view with cursor pagination. |
| **Broker Mode** | Reads broker-backed DLQ messages when the service advertises support. |
| Queue / stage / task / limit filters | Restrict the current mode's query. |
| **Apply Filters** | Reloads from the beginning with current filters. |
| **Load Next Page** | Follows the indexed cursor. |

### Confirmation and safety behavior

Status changes, deletes, retries, and other destructive operations use explicit
confirmation. When a dialog presents a challenge phrase, type it exactly. A
confirmation changes only the resource named in the dialog; closing or
cancelling the dialog has no effect.

## App Boundaries

The frontend lives in:

- source: `apps/studio/src`
- build config: `apps/studio/vite.config.ts`
- runtime Nginx template: `apps/studio/nginx/default.conf.template`
- package scripts: `apps/studio/package.json`

Key dependencies include:

- React
- React Router
- Vite
- Vitest
- `@xyflow/react` for execution and topology views

## Development Mode

Use Node.js 24.22.1 or a newer patched 24.x release for frontend development,
tests, and builds. Node 24.22.1 includes the CVE-2026-111497 Brotli decoder fix.
The Docker builder and CI use the version pinned in `apps/studio/.nvmrc`.
The package engine requirement is enforced by `apps/studio/.npmrc`.
Frontend npm commands and the dependency-audit entrypoint also check the running
Node version, including when dependencies were installed before switching Node.

With [nvm](https://github.com/nvm-sh/nvm), select the pinned version and install
dependencies:

```bash
cd apps/studio
nvm install
nvm use
npm ci
```

Start the dev server:

```bash
STUDIO_BACKEND_URL=http://localhost:8000 npm run dev
```

Or via the frontend Makefile:

```bash
cd apps/studio
make sync
STUDIO_BACKEND_URL=http://localhost:8000 make dev
```

### Vite proxy behavior

During development, Vite proxies `/studio/*` to:

- `process.env.STUDIO_BACKEND_URL` when set
- otherwise `http://localhost:8000`

This means frontend code should continue calling relative paths such as:

- `/studio/services`
- `/studio/tasks/search`

The browser still sees a same-origin contract from the app’s point of view.

## Production Mode

The production image is built from the repo root:

```bash
docker build -f apps/studio/Dockerfile -t relayna-studio-frontend .
```

On a busy development host, use
`RAYON_NUM_THREADS=1 make -C apps/studio docker-build` to limit the bundler's
Rayon thread pool. This does not cap Docker or Node as a whole. Leave the
variable unset for the default parallelism. The build excludes local coverage
reports, bundles and TypeScript build state so regenerating them can reuse
the cached image build.

Tag releases publish the frontend image to GHCR as:

```text
ghcr.io/relayna/relayna-studio-frontend
```

The image:

- builds the SPA with Node
- serves static assets with Nginx
- proxies `/studio/*` to `${STUDIO_BACKEND_UPSTREAM}`

Runtime environment:

- `STUDIO_BACKEND_UPSTREAM=studio-backend:8000`
- `PORT=80`

Run example:

```bash
docker run --rm -p 127.0.0.1:8080:80 \
  -e STUDIO_BACKEND_UPSTREAM=host.docker.internal:8000 \
  relayna-studio-frontend
```

### Nginx routing behavior

Production routing is intentional:

- `/studio/*`
  - proxied to the Studio backend
- `/`
  - serves static assets or falls back to `index.html`

That fallback preserves deep links such as:

- `/services`
- `/tasks/search`

If you get `404` on those routes in production, the Nginx fallback is broken or
missing.

## Frontend-Backend Contract

The frontend API layer in `apps/studio/src/api.ts` calls only backend routes.

Primary requests include:

- `/studio/services`
- `/studio/gateway/services`
- `/studio/services/search`
- `/studio/tasks/search`
- `/studio/tasks/{service_id}/{task_id}`
- `/studio/services/{service_id}/events`
- `/studio/tasks/{service_id}/{task_id}/events`
- `/studio/services/{service_id}/logs`
- `/studio/tasks/{service_id}/{task_id}/logs`
- `/studio/services/{service_id}/workflow/topology`
- `/studio/services/{service_id}/dlq/messages`
- `/studio/services/{service_id}/broker/dlq/messages`
- `/studio/failed-tasks`
- `/studio/failed-tasks/{service_id}/{failure_id}`

Important constraint:

- the browser does not call registered service `base_url` values directly

That is a design rule, not an incidental implementation detail.

## Environment And Config Reference

### Development

| Variable | Default | Purpose |
| --- | --- | --- |
| `STUDIO_BACKEND_URL` | `http://localhost:8000` | Target for Vite dev proxy for `/studio/*`. |

### Production container

| Variable | Default | Purpose |
| --- | --- | --- |
| `STUDIO_BACKEND_UPSTREAM` | `studio-backend:8000` | Nginx upstream for proxied `/studio/*` requests. |
| `PORT` | `80` | Nginx listen port. |

## UI Data Model Guidance

### Service registry views

The UI manages service records with fields including:

- `service_id`
- `name`
- `base_url`
- `environment`
- `auth_mode`
- `tags`
- optional `log_config`
- optional `metrics_config`
- optional `trace_config`

These are not cosmetic fields. They determine how the backend resolves and
federates the service.

The registered-services screen reads this data through the shared
`StudioServicesProvider`, which polls `/studio/services` roughly every 60
seconds so backend health-refresh results appear without a manual browser
reload. The explicit `Reload List` action remains available for operator-driven
refreshes.

The same screen exposes a Gateway Import panel. Its `Open Export` link points
to `/studio/gateway/services`, a backend catalog that Relayna Gateway Admin can
use to preview and import Studio-registered services. The export maps Studio
`service_id` to `studio_service_id`, provides a lowercase Gateway-safe `name`
and `default_route_pattern`, appends stable fingerprints when normalized names
would collide, and omits Studio log, metric, trace, and credential
configuration.

In a deployment where Gateway runs outside the Studio namespace, configure
Gateway with the Studio backend origin, for example:

```bash
RELAYNA_STUDIO_BASE_URL=http://relayna-studio-backend.studio.svc.cluster.local:8000
RELAYNA_STUDIO_TOKEN=optional-admin-or-service-token
```

The Admin portal should fetch
`$RELAYNA_STUDIO_BASE_URL/studio/gateway/services`, show the returned
`display_name`, `studio_service_id`, `environment`, `status`, `base_url`, tags,
and `default_route_pattern`, then let the operator choose which records to
import. Studio provides metadata and route suggestions only; Gateway remains
the owner of traffic credentials, enabled state, policy, budgets, limits, and
fail-closed runtime enforcement.

For Loki-backed log views, the service editor now exposes AKS-friendly inputs in
addition to the raw generic contract:

- `service label key`
- `service label value`
- `app label key`
- `log pod label`
- `log pod match`
- `log pod value template`
- `task match mode`
- `task match template`

The UI maps those inputs back into the backend `log_config`:

- `service label key` + `service label value`
  - become one entry in `service_selector_labels`
- `app label key`
  - becomes `source_label`
- `log pod label`, `log pod match`, and `log pod value template`
  - become `pod_label`, `pod_match_mode`, and `pod_value_template`
  - default to exact `pod="{pod}"` filtering
  - can target AKS/Alloy `instance` labels with a regex template such as
    `{namespace}/{pod}:.*`
- `task match mode`
  - controls whether task detail logs use a Loki label, plain-text contains
    query, or regex query
- `task match template`
  - is rendered with `{task_id}` when task matching uses `contains` or `regex`

Recommended AKS example:

- `service label key`: `service`
- `service label value`: `checker-service`
- `log pod label`: `instance`
- `log pod match`: `regex`
- `log pod value template`: `{namespace}/{pod}:.*`
- `app label key`: `app`
- `task match mode`: `contains`
- `task match template`: `{task_id}`

That lets the service page query all logs under the shared `service` label while
the task page finds logs whose line text mentions the current task ID.

For Prometheus-backed metric views, the service editor exposes provider,
backend URL, namespace, selector labels, runtime service label value, step, and
task-window padding fields. These map to backend `metrics_config` and drive
service metrics, task-window Kubernetes metrics, aggregate Relayna runtime
charts, and the exact task resource sample panel.

For Tempo-backed trace views, the service editor exposes provider, backend URL,
optional public URL, tenant ID, and query path fields. These map to backend
`trace_config`. The task detail page uses that config to load traces through:

```text
GET /studio/tasks/{service_id}/{task_id}/traces
```

### Task search and task detail

With an environment selected, Task Search and Failed Tasks enumerate
matching services and merge their pages in descending order. A free slot
starts the next service immediately, up to four reads per operation. A
filter or scope change stops new reads for the superseded query. In-flight
reads can finish and their obsolete results are ignored. Service errors
remain visible alongside any usable results.

### Measuring scoped reads

From `apps/studio`, run the local scheduling probe with the pinned Node version.

```sh
node scripts/measure-scoped-reads.mjs
```

Each fleet size runs 20 times. The first service waits 100 ms and the others
wait 10 ms. Only the last service returns a match. The probe reports the
median and 95th percentile in milliseconds. **Match** measures arrival of the
matching response inside the helper. **Page** measures completion of the
merged page, which is when the UI can display the result. Network, database
and rendering time are excluded. The probe checks the result and enforces
the four-read ceiling without imposing wall-clock thresholds on CI.

In a local comparison with Node 24.22.1, the complete-page timings were as follows.

| Services | 1.14.0 median | 1.14.0 p95 | 1.16.0 median | 1.16.0 p95 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 101.3 | 103.2 | 101.6 | 106.8 |
| 4 | 101.0 | 103.4 | 101.5 | 103.3 |
| 12 | 124.2 | 147.7 | 101.3 | 102.8 |
| 40 | 208.0 | 214.5 | 136.1 | 149.6 |

The largest gains occur when one slow read used to delay later groups.
If all services take the same time, the same number of four-slot rounds
is still required. For production comparisons, measure from submit to the
first rendered match and to the settled page, separating partial responses
and grouping requests by fleet size. Avoid recording task IDs or payloads.

### Task identity and evidence

The UI addresses tasks as:

```text
service_id + task_id
```

That is why the backend and docs treat `service_id` as part of the identity
model. In a federated control plane, `task_id` alone is not globally safe.

Task views may also render:

- correlation-based joins
- lineage joins
- event timelines
- execution graphs
- logs
- metrics
- trace correlation spans

Task detail log behavior is now intentionally lifecycle-aware:

- the page derives an automatic `from` / `to` window from queued-to-terminal
  task activity when possible
- the page still allows a manual override when the automatic window is too
  narrow or no usable timestamps are available
- when the service has `source_label` configured, source/app suggestions are
  discovered from the returned logs and exposed as input suggestions rather than
  a hard-coded list

Task detail trace behavior is optional:

- if no `trace_config` is registered, the Trace Correlation section shows a
  non-error empty state
- if trace IDs are present in task detail, observations, or log fields, Studio
  queries Tempo through the backend
- span rows open a Studio-native detail modal instead of sending the operator to
  Tempo's raw API response
- the trace action can apply the trace ID to the task log text filter so logs
  and spans can be compared in one task view

### Portable services

The [Studio 1.18.2 backend](studio-backend.md#portable-service-discovery-and-history)
uses the capabilities saved at registration. Refresh a registration when the
service advertises new capabilities. **Services**, the service overview and **Task Detail**
show the advertised mode and backend, for example **Interactive · Spooltail**
or **Standard · RabbitMQ + Redis**. The service overview also identifies
output, side effects and advertised graceful cancellation. Missing profile
data on an older registration does not imply standard mode.

| Task | What to check |
| --- | --- |
| Standard report | Open **Task Result** for the completed `result.text`. |
| Interactive review | Inspect the approval prompt. Check Task controls or respond in the originating client, then verify the worker decision. |
| Conversational translation | Check published content, compare two retained revisions and review per-version usage. |

**Reload Timeline** refreshes both status and retained history from the
registered service on either provider. A missing read is unavailable. A
successful empty read means no retained events. The execution path can
include Gateway and Cell observations. Spooltail counters appear only when
reported. Messages, follow-up input and finish remain in the originating
client. A task history flag alone grants no recovery actions. Service
permissions and advertised recovery routes still apply.

### Follow a Bridge task

Start the [SDK 1.19.0 report demo](https://github.com/Relayna/relayna-sdk/blob/sdk-v1.19.0/docs/bridge.md#run-the-report-demo)
and configure [protected reads](studio-backend.md#read-a-protected-bridge-service).
Submit from the originating client. With Studio open, replace
`report-42` in `/tasks/monthly/report-42` with the returned task ID.

**Bridge activity** appears when the service reports Bridge metadata.
An HTTP call or wrapped MCP tool can show **Requesting** and a final result
without intermediate text. A job shows only observed progress. A missing
percentage differs from a reported zero. For a streaming task, reload the
page mid-stream. Studio rebuilds the partial text from retained deltas in
sequence order. Missing or conflicting pieces suppress the preview. Check
the separately published final result. A failed operation with
`outcome_unknown` needs reconciliation against the original upstream
request. Never resubmit it just to check the outcome.

The live view uses the service's portable status stream through Studio.
It reloads authorized history after changes, cursor gaps or reconnects.
When streaming is unavailable Studio checks active tasks every three
seconds. An explicit stream denial stops automatic updates. **Reload**
is always available. Closing the page leaves the worker running.

**MCPBridge** calls a configured upstream MCP tool in the worker.
The optional [MCP Tasks server](https://github.com/Relayna/relayna-sdk/blob/sdk-v1.19.0/docs/bridge.md#serve-a-bridge-tool-through-mcp-tasks)
is a separate client-facing protocol. Register an independently authorized
portable HTTP URL in Studio. Keep MCP discovery, submission and owner-scoped
MCP operations in the originating MCP client. An MCP-only endpoint cannot
be registered as a portable service.

### Decide or cancel a task

For an active administrator with a [service grant](studio-backend.md#delegate-portable-task-actions),
**Task controls** can appear below the timeline. If absent, check access
and refresh the registration. Use the originating client for unsupported
actions and for submissions, questions and conversation messages.

1. Match the service, environment and task ID. Check the current prompt,
   deadline and revision before choosing **Approve** or **Deny**.
   If history and latest status disagree about the request, Studio shows
   **State unknown** and withholds both decisions. Reload to check again.
   When the backend supports prompt checks, Studio also verifies the
   reviewed text against the live prompt before dispatch.
   Approval may authorize a real external write. **Request cancellation**
   asks the worker to stop. A remote job or request may still finish.
2. Review the consequence and type the task ID to confirm. A changed event,
   stale question or expired approval invalidates the decision.
3. Check the worker's later status and interaction disposition. A receipt
   alone confirms no final result. A denial can produce `approval_denied`.
   If disconnected after confirming, inspect the audit log and reload the
   original task. Never repeat an ambiguous operation. Studio allows one
   dispatch attempt per task, including a cancellation.

### Interaction history

The [Interaction Timeline](operator-tour.md#inspect-an-interactive-task)
reads `meta.interaction` from the existing task detail response. It works with
both portable task history and older Spooltail history. A service can
advertise `relayna.interactions.v1` and still have ordinary tasks. Studio shows
interaction rows for records with a nonnegative integer revision that match
the task and service being viewed. Conversation events can also appear without
an interaction record.

Studio preserves history order, shows the newest entry first and checks the
separately fetched latest status. If only the latest status is available, the
panel says so. Use **Reload** on Task Detail for a new snapshot. For services
without a task history flag, the live Studio event stream updates the separate
**Task Timeline**.

Questions and approvals show their prompt, choices and deadline when provided.
Feedback shows the worker's action, interaction ID, disposition and reason.
The panel omits action inputs and arbitrary metadata. A parent ID without a
known matching service stays plain text. Following a link uses the normal
task detail permission checks. The timeline is read-only. Only the separate
[Task controls](#decide-or-cancel-a-task) can send an approval decision.

### Conversation evidence

Studio retains the `conversation` settings for portable services
advertising `relayna.conversation.v1`. Legacy registrations can retain just
the flag. Service details show settings only for a complete v1 descriptor.
Task evidence uses the existing authorized history and latest status reads
independently of capability refresh.

- `meta.conversation.reply_to` ties a worker's `message` to an interaction.
  A content revision belongs to one task. Its `parent_content_revision`
  identifies the earlier publication used for that output. A link to another
  task uses the separate `meta.interaction` parent fields.
- The highest retained `sequence` for an active interaction revision supplies
  cumulative partial text. Supersession, publication and terminal status
  clear it. The retained update count excludes repeated or regressing
  sequences. **Reload** refreshes this snapshot. Partials cannot be compared.
- [Comparison](operator-tour.md#compare-published-content) uses complete
  `result.text` values with positive content numbers. Duplicate publications
  count once. Conflicting copies are unavailable. Text renders literally,
  including source URLs. Missing, oversized (over 32,768 UTF-16 code units)
  and credential-like values are withheld. The generic broker result JSON
  view is suppressed for conversation tasks.
- If approval is evident, Studio hides drafts and only shows published
  output on completion. Services must enforce approval and omit secrets and
  unreleased content before recording events. Display filters cannot secure
  data already delivered to a browser.
- **Queued to first output** uses the interval from the queued timestamp
  to the first retained partial or publication with visible text. Missing or
  reversed timestamps yield `n/a`. **Task tokens** sums tokens from retained
  Gateway observations across the whole task. No observations means unavailable.
  An unavailable export can leave older observations visible.
- **Version usage** reads optional `meta.revision_usage` alongside
  `meta.conversation` on non-partial `running`, `revising` and `completed`
  publications. Each positive `content_revision` appears once, even if a
  worker repeats it at completion. Missing values can be filled by a replay.
  Conflicting fields stay unavailable. A text conflict withholds the whole
  version from comparison and metering.
- **Render time** is the worker's elapsed `latency_ms` for that version.
  The worker can also report `model`, `reused_segments`, `input_tokens`,
  `output_tokens` and `estimated_cost_usd`. Studio shows a token total only
  when both counts are available. It never divides task usage among versions
  or adds the service estimates to the Gateway estimate.

### Workflow, logs, events, and DLQ views

These views depend on backend support:

- workflow pages depend on federated workflow routes
- log pages depend on Studio-side `log_config`
- metric pages depend on Studio-side `metrics_config`
- trace panels depend on Studio-side `trace_config`
- event views depend on Studio event ingestion or service-scoped event reads
- DLQ pages depend on service DLQ routes

DLQ views now have two explicit modes:

- indexed mode
  - uses `/studio/services/{service_id}/dlq/messages`
  - shows indexed Relayna DLQ records with pagination and replay/index metadata
- broker mode
  - uses `/studio/services/{service_id}/broker/dlq/messages`
  - is enabled only when the service capability document advertises `broker.dlq.messages`
  - is a live emergency inspection path and does not show `dlq_id`, replay state, or pagination

Task detail remains indexed-first. When indexed DLQ data is empty and broker
inspection is supported, the UI links operators into broker mode instead of
automatically replacing the indexed view.

### How operators use the broker DLQ mode

From the UI point of view, broker mode is a separate inspection path:

1. open `/services/:serviceId/dlq`
2. switch to broker mode, or follow the task-detail CTA when indexed DLQ data
   is empty
3. optionally filter by `task_id`
4. inspect live message headers and bodies coming from
   `/studio/services/{service_id}/broker/dlq/messages`

The frontend does not infer broker support on its own. It waits for the service
capability document to advertise `broker.dlq.messages`, then enables the broker
mode affordances.

Expectations to communicate to operators:

- indexed mode is the normal operational view
- broker mode is the emergency or drift-recovery view
- broker mode does not provide `dlq_id`, replay state, or pagination because
  the underlying service route is reading live broker messages rather than the
  indexed Redis model

The frontend is intentionally thin here: if the backend cannot provide a route,
the UI should degrade rather than invent client-side service calls.

### Failed Tasks page

The global Failed Tasks page reads `/studio/failed-tasks` through the Studio
backend and is meant for cross-service terminal failure triage. Operators can
filter by service, queue, DLQ, task, worker, error type, status,
investigation status, and page size.

Each list item keeps the Studio `service_id` attached to the task reference so
links remain unambiguous in a federated deployment. When the backend returns
`next_cursor`, the UI exposes `Load Next Page` and appends the next aggregate
page.

Opening a failure detail shows:

- payload preview and raw payload metadata
- error message or traceback
- recent logs
- metadata and task reference context
- investigation note/operator inputs
- retry target queue, retry note, and optional JSON payload override

The retry action validates the override payload as JSON before confirmation or
submission. Malformed input stays on the page with a validation error instead
of sending a retry request.

When the Studio backend is configured for failed-task email notifications, the
page also shows email delivery controls. Operators can enable or disable
automatic delivery and save a batch wait period from `0` seconds through
`604800` seconds. `0` sends one email per failed task; a positive value batches
failures discovered during that wait window into one email.

## Local Verification

Use the [source startup steps](getting-started.md#run-from-source) or the
[standalone stack](getting-started.md#start-the-standalone-stack). From any
directory, check the browser origin before signing in. Use port 8080 instead
of 5173 for the local Compose binding.

```bash
origin=http://127.0.0.1:5173
curl -I "$origin/services"
curl -I "$origin/tasks/search"
curl -sS -o /dev/null -w '%{http_code}\n' "$origin/studio/services"
```

Both deep links should return the HTML app. The protected API should
return 401 when signed out. In the browser, sign in and verify the registry
loads, Task Search keeps the selected environment and task details use
same-origin requests. Only administrators see service editing controls.

## Troubleshooting

### Proxy mismatch

Symptoms:

- frontend loads, but all API calls fail
- browser dev tools show failed `/studio/*` requests

Checks:

- in dev, confirm `STUDIO_BACKEND_URL`
- in production, confirm `STUDIO_BACKEND_UPSTREAM`
- confirm the backend is actually listening on the expected host and port

### Deep-link 404s

Symptoms:

- refreshing `/services` or `/tasks/search` returns `404`

Checks:

- confirm the Nginx `try_files $uri $uri/ /index.html;` fallback exists
- confirm your reverse proxy in front of Nginx preserves SPA routing behavior

### CORS or origin assumptions

The normal deployment model avoids browser CORS complexity because the frontend
and backend share one public origin and Nginx proxies `/studio/*`.

If you split origins in development or staging, you own the extra browser and
proxy configuration. The current app is designed around same-origin fetches.

### Empty UI

Symptoms:

- the shell loads, but service and task views are empty

Checks:

- confirm the backend has a valid Redis connection
- confirm at least one service is registered
- confirm capability refresh succeeded for that service
- confirm the backend can reach the registered service `base_url`
- confirm events, logs, workflow, or DLQ panels are not empty simply because the
  service does not expose those routes

## Related Docs

- [Getting Started](https://github.com/Relayna/relayna-sdk/blob/main/docs/getting-started.md) for making a downstream service
  Studio-compatible
- [Studio Backend](studio-backend.md) for backend runtime, PostgreSQL, Redis, and route
  behavior

## Recovery Center

The **Recovery** workspace accepts an exact failure selection from **Failed
Tasks**, previews eligibility and overrides, and provides small-batch execution,
pause/resume/stop, and linked outcome reports. See [Recovery Center](studio-recovery-center.md)
for execution semantics and the distinction between accepted retries and observed
completion. Recovery dispatch requires an administrator and PostgreSQL.

## Queue & Worker Cockpit

Open **Queues & Workers** (`/queues`) or use the shortcut on a service page.
The global environment selector and the cockpit service selector constrain all
reads and investigation links. The page refreshes every 30 seconds while visible;
**Refresh evidence** rereads the current scope. Up to four services are read at
once. Read-only members can use this diagnostic workspace.

Each service shows independent pressure, worker and metrics source states. A
successful service snapshot can contain unsupported, unavailable or partial
sources. Empty worker records do not establish absent consumers; only an observed
queue consumer count of zero does. Historical or unavailable values never become
zero. Queue/source observations are not summed across providers or services.

Queue cards show ready and unacknowledged counts, consumers, oldest-message age,
and queue arrival/completion rates only when supplied. Drain estimates require
fresh ready + unacknowledged backlog and compatible rates for the same queue and
source, with an explicit rate window. If arrival meets/exceeds completion, the
card says **Not draining**. Otherwise the estimate is backlog divided by net
completion rate; it assumes constant rates. Missing inputs produce **Unknown**.
SDK publish/start metrics are not substituted for broker arrivals/completions.

Worker source timestamps expire independently of the configured heartbeat
tolerance; cached worker and lease labels stop claiming freshness when their
source ages out, including during a pending refresh. Timezone-less timestamps
cannot establish freshness, and lease labels preserve the backend verdict.

Worker cards show the provider's running flag and the age of its reported
heartbeat/activity timestamp independently. Periodic liveness remains **Unknown**:
the current worker-health contract does not declare heartbeat cadence, and SDK
task-activity timestamps advance at task boundaries. An idle or long-running
healthy worker can have an older timestamp. Old/missing activity is never an
absence verdict. A current source read is evidence availability, not proof that
every worker is alive. Lease owner, acquisition, heartbeat, expiry, stage and
attempt remain visible, including expired leases on a worker that reports running. Lease/task links open existing investigations.
Service-scoped handler p95 and active-task metrics help investigate slow handlers;
lease age alone is not a latency verdict. Retry and DLQ trends cover the last
15 minutes using 5-minute Prometheus rate windows, preserve missing samples, and
link to Failed Tasks and DLQ investigation. No runtime operations are provided.

## Reliability workspace

Open **Reliability** to define service/environment goals and owner recipients,
preview evidence, inspect delivery diagnostics, and export Prometheus/Alertmanager
configuration. Saving does not deploy external rules. Missing/stale/unsupported
measurements stay explicit; business success and end-to-end latency require durable
accepted-work cohort aggregates. See [Reliability goals](studio-reliability.md).

## Studio Health and Integration Doctor

Open **Health** in primary navigation (`/health`). Studio evidence has global
control-plane scope even when the environment selector is set. The Doctor
service selector follows the selected environment and displays service identity
and environment on every report. A service can link directly to
`/health?service_id=<id>`; the selected environment remains part of the URL.

Select a service to inspect stored evidence. Administrators can **Run integration
check** with an optional known task ID for Loki matching. Read-only members can
inspect existing diagnostics but cannot trigger live checks or browse audit.
The audit browser is explicitly global across environments and returns only the
newest 50 matching records from the existing endpoint. Exact actor/action/target
filters, empty results, absent PostgreSQL storage and permission errors are
shown separately.

Missing values display “not established”; unsupported/unconfigured sources and
successful empty queries remain distinct from unavailable sources. Each card
shows scope, timestamps, evidence and a next check. “Last event refresh” is a
completed pull attempt and may have returned no events. “Notification delivery”
is provider acceptance, not inbox receipt. A stopped local loop or old task
activity does not establish a missing worker. Use a known task across the feed,
indexed events and matching logs to validate an integration end to end.
