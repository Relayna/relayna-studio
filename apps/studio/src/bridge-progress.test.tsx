import { act, render, renderHook, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BridgeProgress, bridgeProgress } from "./bridge-progress";
import { usePortableUpdates } from "./portable-updates";
import type { StudioTaskDetail } from "./types";

const identity = { service_id: "reports", task_id: "november" };
type Event = Record<string, unknown>;
const step = (phase: string, more: Event = {}) => ({ status: "running", meta: { bridge: { phase, ...more } } });
const chunk = (sequence: number, delta: string) => ({ ...step("streaming", { sequence, delta }), event_id: String(sequence) });
const done = { status: "completed", result: { text: "Final" } };
const failure = (code: unknown) => ({ status: "failed", meta: { bridge: { code } } });
function detail(events: Event[], event?: Event): StudioTaskDetail {
  return {
    ...identity, task_ref: { ...identity, parent_refs: [], child_refs: [] },
    service: { service_id: "reports", name: "Reports", base_url: "https://example.test", tags: [],
      environment: "test", auth_mode: "internal_network", status: "healthy", capabilities: { supported_routes: ["status.events"] } },
    history: { ...identity, count: events.length, events },
    latest_status: event && { ...identity, event }, joined_refs: [], join_warnings: [], errors: [],
  };
}
function activity(events: Event[], event?: Event) {
  const progress = bridgeProgress(detail(events, event));
  return progress && <BridgeProgress progress={progress} />;
}

it("orders and deduplicates retained and live deltas and publishes only final text on completion", () => {
  const events = [chunk(2, " world"), chunk(1, "Hello"), chunk(2, " world")];
  const { rerender } = render(activity(events, chunk(3, "!")));
  expect(screen.getByText("Hello world!")).toBeVisible();
  expect(screen.getByText(/3 deltas/)).toBeVisible();
  rerender(activity(events, done));
  expect(screen.getByText("Final")).toBeVisible();
  expect(screen.queryByText(/Hello/)).toBeNull();
  rerender(activity([chunk(1, "x")], { ...done, result: { text: "x".repeat(65536) } }));
  expect(screen.getByText("Final result")).toBeVisible();
});

it("uses fresh terminal evidence for a retry without replaying the previous stream", () => {
  const first = "2026-10-02T07:32:00Z";
  const next = "2026-10-02T07:33:00Z";
  const failed = { ...failure("timeout"), timestamp: first };
  const completed = { ...done, timestamp: next };
  const retained = [
    { ...chunk(1, "old"), timestamp: "2026-10-02T07:31:55Z" }, failed,
    { ...chunk(1, "new"), timestamp: "2026-10-02T07:32:59Z" },
  ];
  const { rerender } = render(activity(retained, completed));
  expect(screen.getByText("Final")).toBeVisible();
  expect(screen.queryByText(/timeout|Incomplete replay/)).toBeNull();
  rerender(activity([...retained, completed], failed));
  expect(screen.getByText("Final")).toBeVisible();
  rerender(activity([failed], completed));
  expect(screen.getByText("Final")).toBeVisible();
  for (const timestamp of [undefined, first, "2026-10-02T07:31:00Z"]) {
    rerender(activity([failed], { ...done, timestamp }));
    expect(screen.getByText("timeout")).toBeVisible();
    expect(screen.queryByText("Final")).toBeNull();
  }
});

it("never offers a draft after a terminal status, even without publishable final text", () => {
  const events = [chunk(1, "private draft")];
  const { rerender } = render(activity(events));
  expect(screen.getByText("private draft")).toBeVisible();
  for (const terminal of [
    { status: "cancelled" }, { status: "failed" }, { status: "completed" },
    ...[" ", "Bearer private", "x".repeat(131073)].map(text => ({ ...done, result: { text } })),
  ]) {
    rerender(activity(events, terminal));
    expect(screen.getByText("Bridge activity")).toBeVisible();
    expect(screen.queryByText(/Partial output|private|Final result/)).toBeNull();
  }
});

it("withholds gaps, secrets, gated drafts and conflicting or excessive fragments", () => {
  const { rerender } = render(activity([chunk(2, "private")]));
  expect(screen.getByText(/Incomplete replay/)).toBeVisible();
  for (const events of [
    [chunk(1, "private"), chunk(1, "conflict")],
    [chunk(1, "Bearer "), chunk(2, "private")],
    [chunk(1, "private"), { status: "waiting_for_approval" }],
    [chunk(1, "private"), chunk(2, "a".repeat(131072))],
    [chunk(0, "private")], [chunk(1.3, "private")],
  ]) {
    rerender(activity(events));
    expect(screen.queryByText(/private/)).toBeNull();
  }
  rerender(activity([{ ...chunk(1, "private"), task_id: "foreign" }, step("private")]));
  expect(screen.queryByText("Bridge activity")).toBeNull();
});

it("separates known zero from absent progress and explains ambiguous results without offering retry", () => {
  const { rerender } = render(activity([step("submitting"), step("polling"), step("waiting", { progress: 0 })]));
  expect(screen.getByRole("progressbar")).toHaveAttribute("value", "0");
  rerender(activity([step("waiting", { progress: 101 })]));
  expect(screen.queryByRole("progressbar")).toBeNull();
  rerender(activity([], failure("outcome_unknown")));
  expect(screen.getByText(/Do not repeat/)).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
  rerender(activity([], failure("tool_error")));
  expect(screen.getByText(/configured MCP tool/)).toBeVisible();
  rerender(activity([], failure("private")));
  expect(screen.queryByText(/private/)).toBeNull();
  rerender(activity([], failure(null)));
  expect(screen.getByText(/worker logs/)).toBeVisible();
});

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
function follow(event: Event, ...responses: (Response | Error)[]) {
  vi.useFakeTimers();
  const fetch = vi.fn(async () => {
    const next = responses.shift();
    if (next instanceof Error) throw next;
    return next;
  });
  vi.stubGlobal("fetch", fetch);
  const update = vi.fn();
  const hook = renderHook((value: StudioTaskDetail) => usePortableUpdates(value, update), { initialProps: detail([], event) });
  return { ...hook, update, fetch };
}

it.each(["gap", "changed", "idle"])("replays authorized history after %s, stops at terminal and on unmount", async state => {
  const next = detail([], done);
  const { fetch, result, update, rerender, unmount } = follow(chunk(1, "A"), response({ state }), response(next));
  await advance(1);
  expect(fetch).toHaveBeenCalledWith("/studio/tasks/reports/november/changes?after=1", expect.anything());
  expect(result.current).toMatch(state === "gap" ? /gap/ : /live/);
  await advance(300);
  expect(update).toHaveBeenCalledWith(next);
  rerender(next);
  unmount();
  await advance(6000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("falls back to authorized reads after disconnect, reconnects and clears access on denial", async () => {
  const { result, update } = follow(chunk(1, "A"), new Error("offline"), new Error("offline"), response({}, 403));
  await advance(1);
  expect(result.current).toMatch(/3 seconds/);
  await advance(3000);
  expect(result.current).toMatch(/reconnecting/);
  await advance(5000);
  expect(update).toHaveBeenCalledWith(null);
});

it("resumes on visibility and falls back without a stream cursor", async () => {
  const next = detail([], done);
  const { result, update } = follow(step("requesting"), response(next));
  expect(result.current).toMatch(/3 seconds/);
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  await advance(1);
  expect(update).toHaveBeenCalledWith(next);
});

it("keeps explicit joins on authorized same-task snapshots only", async () => {
  const joined = detail([], step("polling"));
  joined.joined_refs = [{ task_ref: joined.task_ref, join_kind: "correlation_id", matched_value: "session" }];
  joined.join_warnings = [{ code: "partial", detail: "Limited evidence" }];
  const next = detail([], done);
  const denied = { ...next, errors: [{ code: "upstream_auth_failure", detail: "Denied", retryable: false }] };
  const { fetch, update, rerender } = follow(step("polling"), response(next), response(denied),
    response({ ...next, task_id: "other" }), response({ ...next, service_id: "other" }));
  rerender(joined);
  await advance(3000);
  expect(fetch).toHaveBeenCalledWith("/studio/tasks/reports/november?join=none", expect.anything());
  expect(update).toHaveBeenCalledWith({ ...next, joined_refs: joined.joined_refs, join_warnings: joined.join_warnings });
  for (const expected of [denied, null, null]) {
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await advance(1);
    expect(update).toHaveBeenLastCalledWith(expected);
  }
});

it("stops following a normalized portable terminal status", async () => {
  const { fetch } = follow({ ...chunk(1, "A"), status: " ERRORED " });
  await advance(4000);
  expect(fetch).not.toHaveBeenCalled();
});

it.each([200, 403])("does not retry a stream that denied the read (%s)", async status => {
  const { result, fetch } = follow(chunk(1, "A"), response({ state: "denied" }, status));
  await advance(10000);
  expect(result.current).toMatch(/denied/);
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
  await advance(1);
  expect(fetch).toHaveBeenCalledTimes(1);
});
