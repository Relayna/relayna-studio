import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useSearchParams } from "react-router-dom";
import { RunMonitor } from "./RunMonitor";
import type { LoadRun } from "../load-testing";
import type { ServiceRecord } from "../types";
const mocks = vi.hoisted(() => ({ workspace: vi.fn(), request: vi.fn() }));
vi.mock("../api", () => ({ requestJson: mocks.request }));
vi.mock("../monitor-workspace", () => ({ MonitorWorkspace: (props: unknown) => {
  mocks.workspace(props);
  const [params] = useSearchParams();
  return <output data-testid="window" data-query={params.toString()}>{params.get("monitor_window")} / {params.get("monitor_from")} / {params.get("monitor_to")}</output>;
} }));
const service = { service_id: "svc", name: "orders" } as ServiceRecord;
const run = { id: "run1", created_at: "2026-10-03T00:00:00Z", started_at: "2026-10-03T00:01:00Z", finished_at: "2026-10-03T00:03:00Z" } as LoadRun;
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); });
describe("run monitoring window", () => {
  it("opens completed runs at their exact run window without overwriting initialization", async () => {
    render(<MemoryRouter><RunMonitor base="/load" service={service} run={run} active /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("window")).toHaveTextContent("custom / 2026-10-03T00:01:00Z / 2026-10-03T00:03:00Z"));
  });
  it("drops the previous event and task before mounting the new workspace", () => {
    render(<MemoryRouter initialEntries={["/?monitor_run=previous&monitor_task=old&monitor_event=timestamp"]}><RunMonitor base="/load" service={service} run={run} active /></MemoryRouter>);
    const query = new URLSearchParams(screen.getByTestId("window").dataset.query);
    expect(query.get("monitor_run")).toBe(run.id);
    expect(query.has("monitor_event")).toBe(false);
    expect(query.has("monitor_task")).toBe(false);
  });
  it("changes the task source when polling first provides a native execution", async () => {
    const view = render(<MemoryRouter><RunMonitor base="/load" service={service} run={run} active /></MemoryRouter>);
    const before = mocks.workspace.mock.lastCall![0];
    expect((await before.taskSearch({})).count).toBe(0);
    view.rerender(<MemoryRouter><RunMonitor base="/load" service={service} run={{ ...run, chamber: { run_id: "native" } }} active /></MemoryRouter>);
    const after = mocks.workspace.mock.lastCall![0];
    expect(after.taskSourceKey).not.toBe(before.taskSourceKey);
    mocks.request.mockResolvedValue({ items: [{ task_id: "new" }] });
    expect((await after.taskSearch({})).items[0].task_id).toBe("new");
  });
  it("filters retained tasks by ID and status without requesting another run", async () => {
    const tasks = ["failed", "completed"].map((terminal_status, index) => ({ task_id: `task-${index}`, terminal_status, success: index === 1, total_duration_ms: 10 }));
    render(<MemoryRouter><RunMonitor base="/load" service={service} run={{ ...run, tasks }} active /></MemoryRouter>);
    const search = mocks.workspace.mock.lastCall![0].taskSearch;
    expect(await search({ task_id: "task-1" })).toMatchObject({ count: 1, items: [{ task_id: "task-1" }] });
    expect(await search({ status: "failed" })).toMatchObject({ count: 1, items: [{ task_id: "task-0" }] });
    expect(await search({ task_id: "task-1", status: "failed" })).toMatchObject({ count: 0, items: [] });
    expect(mocks.request).not.toHaveBeenCalled();
  });
  it("preserves the operator's chosen window when reopening the same run", async () => {
    render(<MemoryRouter initialEntries={["/?monitor_run=run1&monitor_window=custom&monitor_from=2026-10-02T00:00:00Z&monitor_to=2026-10-04T00:00:00Z"]}><RunMonitor base="/load" service={service} run={run} active /></MemoryRouter>);
    expect(screen.getByTestId("window")).toHaveTextContent("2026-10-02T00:00:00Z / 2026-10-04T00:00:00Z");
  });
  it("advances active windows and pins the final finish time", async () => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-03T00:02:00Z"));
    const live = { ...run, finished_at: undefined };
    const view = render(<MemoryRouter><RunMonitor base="/load" service={service} run={live} active /></MemoryRouter>);
    expect(screen.getByTestId("window")).toHaveTextContent("00:02:00.000Z");
    await act(async () => { vi.advanceTimersByTime(30000); });
    expect(screen.getByTestId("window")).toHaveTextContent("00:02:30.000Z");
    view.rerender(<MemoryRouter><RunMonitor base="/load" service={service} run={run} active /></MemoryRouter>);
    expect(screen.getByTestId("window")).toHaveTextContent("00:03:00Z");
  });
  it("uses paginated exact run tasks rather than global service search", async () => {
    mocks.request.mockResolvedValue({ items: [{ task_id: "task/exact.304", correlation_id: "corr", terminal_status: "failed", completed_at: "2026-10-03T00:03:00Z" }], pagination: { page: 2, total_pages: 3 } });
    render(<MemoryRouter><RunMonitor base="/load" service={service} run={{ ...run, environment: "dev", chamber: { run_id: "execution/1" } }} active /></MemoryRouter>);
    const result = await mocks.workspace.mock.lastCall![0].taskSearch({ cursor: "2", task_id: "task/exact.304", status: "failed" });
    expect(mocks.request).toHaveBeenCalledWith(expect.stringContaining("/execution%2F1/tasks?reference=run1&page=2&page_size=50&search=task%2Fexact.304&status=failed&failed_first=true"));
    expect(result).toMatchObject({ count: 1, next_cursor: "3", items: [{ task_id: "task/exact.304", correlation_id: "corr", environment: "dev", status: "failed", detail_path: "/tasks/svc/task%2Fexact.304" }] });
    mocks.request.mockResolvedValue({ items: [], pagination: { page: 3, total_pages: 3 } });
    expect((await mocks.workspace.mock.lastCall![0].taskSearch({})).next_cursor).toBeNull();
  });
  it("retains bounded legacy tasks and marks missing lifecycle fields honestly", async () => {
    render(<MemoryRouter><RunMonitor base="/load" service={service} run={{ ...run, started_at: undefined, tasks: [{ task_id: "legacy" }] as unknown as LoadRun["tasks"] }} active={false} /></MemoryRouter>);
    const result = await mocks.workspace.mock.lastCall![0].taskSearch({});
    expect(result.items[0]).toMatchObject({ task_id: "legacy", status: "pending", correlation_id: null, first_seen_at: run.created_at, last_seen_at: run.finished_at }); expect(result.next_cursor).toBeNull(); expect(mocks.request).not.toHaveBeenCalled();
  });
});
