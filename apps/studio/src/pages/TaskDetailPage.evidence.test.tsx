import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import type { StudioTaskDetail } from "../types";
import { deriveTaskLogWindow, extractTaskResourceDelta, TaskDetailPage } from "./TaskDetailPage";

const identity = { service_id: "orders", task_id: "one" };
const detail: StudioTaskDetail = {
  ...identity,
  service: {
    service_id: "orders", name: "Orders", base_url: "https://example.test", environment: "test",
    status: "healthy", tags: [], auth_mode: "internal_network", capabilities: { supported_routes: ["broker.dlq.messages"] },
  },
  task_ref: { ...identity, parent_refs: [], child_refs: [], correlation_id: "cart" },
  joined_refs: [], join_warnings: [], errors: [],
};
const graph = {
  task_id: "one", summary: { graph_completeness: "complete" }, topology_kind: "single",
  nodes: [], edges: [], annotations: {}, related_task_ids: [],
};
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

afterEach(() => vi.unstubAllGlobals());

function mount(payload: unknown, read: (url: string) => Response = () => response({ items: [] })) {
  const requests: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    requests.push(url);
    return url.endsWith("?join=none") ? response(payload) : read(url);
  });
  render(
    <MemoryRouter initialEntries={["/tasks/orders/one"]}>
      <Routes><Route path="/tasks/:serviceId/:taskId" element={<TaskDetailPage />} /></Routes>
    </MemoryRouter>,
  );
  return requests;
}

it.each([" DLQ ", "retry_exhausted", "terminal_failed", "failure"])("identifies %s without an indexed DLQ entry", async status => {
  mount({ ...detail, latest_status: { ...identity, event: { status, error: "Job failed" } } });
  expect(await screen.findByText("Job failed")).toBeVisible();
  expect(screen.getByText("Failure summary")).toBeVisible();
  expect(screen.queryByText(/no terminal failure/)).toBeNull();
});

it("distinguishes unavailable timeline and DLQ reads from successful empty reads", async () => {
  let failed = true;
  mount(detail, url => {
    if (url.endsWith("?join=none")) throw new Error("Unexpected refresh");
    if (url.endsWith("?join=all")) return response({ ...detail, dlq_messages: { ...identity, items: [] } });
    return failed ? response({ detail: "Events offline" }, 503) : response({ count: 0, items: [] });
  });
  await screen.findByText("Events offline");
  const count = () => screen.getByText("Timeline Events").parentElement;
  expect(count()).toHaveTextContent("Unavailable");
  expect(screen.queryByText(/No Studio-ingested/)).toBeNull();
  expect(screen.queryByText(/Indexed DLQ data is empty/)).toBeNull();
  expect(screen.getByText(/Inspect live broker DLQ/)).toBeVisible();
  failed = false;
  fireEvent.click(screen.getByText("Reload Timeline"));
  await screen.findByText(/No Studio-ingested/);
  expect(count()).toHaveTextContent("0");
  fireEvent.click(screen.getByText("Load related tasks across services"));
  await screen.findByText(/Indexed DLQ data is empty/);
});

it("does not offer a trace log filter without a log provider", async () => {
  const requests = mount(detail, url => url.endsWith("/trace-path") ? response({
    ...identity, summary: { trace_ids: ["trace"] }, log_metadata: {}, spans: [], edges: [], warnings: [],
    nodes: [{ id: "stage", kind: "stage", label: "Packing", trace_id: "trace", evidence: [] }],
  }) : response({ count: 0, items: [] }));
  fireEvent.click(await screen.findByText("Trace path"));
  await screen.findByText("trace_id=trace");
  expect(screen.queryByText("Filter Logs")).toBeNull();
  expect(requests.some(url => url.includes("/logs"))).toBe(false);
});

it("keeps telemetry selections on join and requests only displayed metrics", async () => {
  const payload = { ...detail, service: { ...detail.service, log_config: { source_label: "pod" }, metrics_config: {} } };
  const requests = mount(payload, url => {
    if (url.endsWith("?join=all")) return response({ ...payload, join_warnings: [{ code: "partial", detail: "Joined" }] });
    if (url.includes("/metrics")) return response({ series: [{ metric: "worker_heartbeat", points: [] }], warnings: [] });
    return response({ count: 0, items: [] });
  });
  fireEvent.click(await screen.findByText("Task Logs", { selector: "summary" }));
  fireEvent.click(screen.getByText("Task Kubernetes Metrics", { selector: "summary" }));
  await screen.findByText(/No task metrics matched/);
  expect(screen.getByText(/Metrics auto window/)).not.toHaveTextContent(/logs|unbounded/i);
  const metrics = new URL(requests.find(url => url.includes("/metrics"))!, "https://example.test");
  expect(metrics.searchParams.getAll("group")).toEqual([
    "cpu_usage", "memory_usage", "restarts", "oom_killed", "pod_phase", "readiness", "network_receive", "network_transmit",
  ]);
  fireEvent.change(screen.getByLabelText("Task log source"), { target: { value: "worker" } });
  fireEvent.change(screen.getByLabelText("Task log window mode"), { target: { value: "1h" } });
  fireEvent.change(screen.getByLabelText("Task metrics window mode"), { target: { value: "manual" } });
  fireEvent.change(screen.getByLabelText("Task metrics from"), { target: { value: "2026-01-01T10:10" } });
  fireEvent.click(screen.getByText("Load related tasks across services"));
  await screen.findByText("Joined");
  expect(screen.getByLabelText("Task log source")).toHaveValue("worker");
  expect(screen.getByLabelText("Task log window mode")).toHaveValue("1h");
  expect(screen.getByLabelText("Task metrics window mode")).toHaveValue("manual");
  expect(screen.getByLabelText("Task metrics from")).toHaveValue("2026-01-01T10:10");
  expect(requests.some(url => url.includes("/logs?") && url.includes("correlation_id=cart") && url.includes("source=worker"))).toBe(true);
});

it("removes the temporary graph text when the clipboard fallback is unavailable", async () => {
  mount({ ...detail, execution_graph: graph });
  fireEvent.click(await screen.findByText("Copy"));
  await waitFor(() => expect(screen.getByText("Selected")).toBeVisible());
  expect(document.querySelector("body > textarea")).toBeNull();
  expect(screen.getByDisplayValue("flowchart LR")).toHaveFocus();
});

it("bounds retained history with valid terminal timestamps from this service and task", () => {
  const from = "2026-01-01T01:00:00Z";
  const to = "2026-01-01T01:10:00Z";
  const events = [
    { status: "queued", timestamp: from },
    { status: "completed", timestamp: "2026-01-01T00:00:00Z" },
    { status: "completed", timestamp: "invalid" },
    { status: "failed", timestamp: from, task_id: "other" },
    { status: "failed", timestamp: from, service_id: "other" },
    { status: " COMPLETED ", event_timestamp: to },
  ];
  const history = { ...identity, count: events.length, events };
  expect(deriveTaskLogWindow({ ...detail, history }, null, "2026-01-02")).toEqual({ from, to, warning: null });
});

it("rejects missing or malformed resource endpoints and preserves numeric zero", () => {
  function delta(cpu: unknown, rss: unknown) {
    const nodes = [
      { ...identity, id: "a", kind: "resource_sample", annotations: { sample_kind: "start", cpu_process_seconds: cpu, memory_rss_bytes: 300 } },
      { ...identity, id: "b", kind: "resource_sample", annotations: { sample_kind: "end", cpu_process_seconds: 5, memory_rss_bytes: rss } },
    ];
    return extractTaskResourceDelta({ ...detail, execution_graph: { ...graph, nodes } });
  }
  for (const bad of [null, " ", false, [], Infinity, "NaN", -1]) {
    expect(delta(bad, 0)).toBeNull();
    expect(delta(0, bad)).toEqual({ cpuSeconds: 5, rssDeltaBytes: null, endRssBytes: null });
  }
  expect(delta("0", 0)).toEqual({ cpuSeconds: 5, rssDeltaBytes: -300, endRssBytes: 0 });
});
