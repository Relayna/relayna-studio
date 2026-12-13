// Read-only documentation fixture for the built Studio UI. No backend or proxy.
import { readFileSync, readdirSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../apps/studio/dist/", import.meta.url));
const types = {
  ".js": "text/javascript",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
  ".ico": "image/x-icon",
  ".png": "image/png",
  ".html": "text/html",
};
const assets = new Map();
for (const file of readdirSync(dist, { recursive: true, withFileTypes: true })) {
  if (!file.isFile() || !Object.hasOwn(types, extname(file.name))) continue;
  const path = join(file.parentPath, file.name);
  assets.set("/" + relative(dist, path).split(sep).join("/"), readFileSync(path));
}

const service_id = "reports-api";
const task_id = "report-042";
const correlation_id = "batch-17";
const identity = { service_id, task_id, correlation_id };
const task_ref = { ...identity, parent_refs: [], child_refs: [] };
const service = {
  service_id,
  name: "Reports API",
  environment: "demo",
  tags: ["synthetic"],
  auth_mode: "internal_network",
  base_url: "https://reports.example.test",
  status: "registered",
  last_seen_at: null,
  capabilities: {
    supported_routes: [
      "status.latest",
      "status.history",
      "execution.graph",
      "events.feed",
      "dlq.messages",
      "failed_tasks.list",
      "failed_tasks.detail",
      "failed_tasks.investigate",
    ],
  },
};
const history = ["queued", "running", "DLQ"].map((status, i) => ({
  ...identity,
  status,
  timestamp: `2026-12-01T09:00:0${i * 4}Z`,
  stage: "render",
}));
const first = history[0].timestamp;
const last = history.at(-1).timestamp;
const reason = "Renderer timed out waiting for the source file";
const taskPath = `/studio/tasks/${service_id}/${task_id}`;
const task = {
  ...identity,
  service_name: service.name,
  environment: service.environment,
  status: "DLQ",
  stage: "render",
  first_seen_at: first,
  last_seen_at: last,
  latest_event_type: "task.DLQ",
  latest_event_at: last,
  latest_ingested_at: last,
  detail_path: taskPath,
};
const events = history.map((event, i) => ({
  ...identity,
  ingest_method: "pull",
  ingested_at: event.timestamp,
  dedupe_key: `event-${i}`,
  out_of_order: false,
  event_type: `task.${event.status}`,
  source_kind: "status",
  component: i ? "worker" : "api",
  timestamp: event.timestamp,
  payload: event,
}));
const failure = {
  ...identity,
  task_ref,
  service_name: service.name,
  failure_id: "failure-042",
  queue_name: "reports.render",
  dlq_name: "reports.dlq",
  source_queue_name: "reports.render",
  status: task.status,
  attempt: 3,
  max_attempts: 3,
  failed_at: last,
  error_type: "TimeoutError",
  error_message: reason,
  investigation_status: "unreviewed",
  retry_status: "not_retried",
  payload_available: true,
};
const message = {
  ...identity,
  task_ref,
  dlq_id: "dlq-042",
  queue_name: failure.dlq_name,
  source_queue_name: failure.queue_name,
  state: "dead_lettered",
  reason,
  dead_lettered_at: last,
  retry_attempt: 2,
  max_retries: 2,
  replay_count: 0,
};
const detail = {
  dlq_messages: { service_id, items: [message], next_cursor: null },
  ...identity,
  service,
  task_ref,
  latest_status: { ...identity, task_ref, event: { ...history.at(-1), error_message: reason } },
  history: { ...identity, count: history.length, events: history },
  execution_graph: {
    ...identity,
    task_ref,
    topology_kind: "shared_tasks_shared_status",
    summary: {
      status: task.status,
      started_at: first,
      ended_at: last,
      duration_ms: 8000,
      graph_completeness: "partial",
    },
    nodes: [
      { id: "task", kind: "task", label: task_id, task_id },
      { id: "attempt", kind: "task_attempt", label: "Render attempt 3", task_id },
    ],
    edges: [{ source: "task", target: "attempt", kind: "stage_transitioned_to" }],
    annotations: {},
    related_task_ids: [],
  },
  joined_refs: [],
  join_warnings: [],
  errors: [],
};
const responses = new Map([
  [
    "/studio/auth/session",
    {
      user: {
        user_id: "tour",
        display_name: "Demo Admin",
        email: "demo@example.test",
        role: "admin",
        status: "active",
      },
    },
  ],
  ["/studio/services", { count: 1, services: [service] }],
  ["/studio/admin/observability-profiles", { profiles: [] }],
  [taskPath, detail],
  [taskPath + "/events", { count: events.length, items: events, next_cursor: null }],
  [
    "/studio/failed-task-email-settings",
    {
      configured: false,
      enabled: false,
      batch_wait_seconds: 0,
      max_batch_wait_seconds: 604800,
      receivers: [],
    },
  ],
  [
    `/studio/failed-tasks/${service_id}/${failure.failure_id}`,
    {
      ...failure,
      body: { task_id, format: "pdf" },
      metadata: { stage: "render" },
      last_logs: [{ timestamp: last, message: "No response after final attempt" }],
    },
  ],
]);

const listings = new Map([
  ["/studio/tasks/search", task],
  ["/studio/failed-tasks", failure],
  [`/studio/services/${service_id}/dlq/messages`, message],
]);

const host = "127.0.0.1";
const port = 22173;
createServer((req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("Content-Security-Policy", "connect-src 'self'");
  if (req.method !== "GET") return res.writeHead(405, { Allow: "GET" }).end();
  if (req.headers.host !== `${host}:${port}`) return res.writeHead(400).end();
  const url = URL.parse(req.url, `http://${host}:${port}`);
  if (!url) return res.writeHead(400).end();
  const { pathname, searchParams } = url;
  if (!pathname.startsWith("/studio/")) {
    const file = assets.has(pathname) ? pathname : "/index.html";
    return res.writeHead(200, { "Content-Type": types[extname(file)] }).end(assets.get(file));
  }
  if (pathname === taskPath + "/events/stream") {
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(": static documentation fixture\n\n");
    return;
  }
  let body = responses.get(pathname);
  const record = listings.get(pathname);
  if (record) {
    const items = [record].filter((row) =>
      [...searchParams].every(([key, value]) => key === "limit" || !value || row[key] === value),
    );
    body = {
      service_id,
      count: items.length,
      items,
      next_cursor: null,
      errors: [],
      scanned_services: [service_id],
    };
  }
  res.writeHead(body ? 200 : 404, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body ?? { detail: "Outside the documentation tour." }));
}).listen(port, host, () => console.log(`Synthetic Studio tour (GET only) http://${host}:${port}/services`));
