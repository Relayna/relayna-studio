import { StrictMode } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ServiceDetailPage } from "./ServiceDetailPage";

const logs = { provider: "loki", source_label: "source", service_selector_labels: { app: "worker" } };
const metrics = { provider: "prometheus", namespace: "prod", pod_label: "pod" };
const service = {
  name: "Worker", service_id: "worker", environment: "prod", tags: [], status: "registered",
  log_config: logs as typeof logs | null, metrics_config: metrics as typeof metrics | null,
};
vi.mock("../services-context", () => ({
  useStudioServices: () => ({ servicesById: new Map([["worker", service]]) }),
}));
vi.mock("../auth-context", () => ({ useStudioAuth: () => ({ isAdmin: false }) }));

let pods: string[];
const requests: URL[] = [];
const fetcher = vi.fn<typeof fetch>();
const urls = (route: string) => requests.filter(url => url.pathname.endsWith("/" + route));

function page() {
  return (
    <MemoryRouter initialEntries={["/services/worker"]}>
      <Routes><Route path="/services/:serviceId" element={<ServiceDetailPage />} /></Routes>
    </MemoryRouter>
  );
}

async function tick(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-04-08T10:00:55Z"));
  service.log_config = logs;
  service.metrics_config = metrics;
  pods = ["alpha"];
  requests.length = 0;
  fetcher.mockImplementation(async (input) => {
    const url = new URL(String(input), "https://studio.test");
    requests.push(url);
    if (url.pathname.endsWith("/pods")) {
      return Response.json({ service_id: "worker", count: pods.length, pods: pods.map(name => ({ name, namespace: "prod" })) });
    }
    if (url.pathname.endsWith("/metrics")) return Response.json({ warnings: [], series: [] });
    if (url.pathname.endsWith("/logs")) {
      return Response.json({ count: 1, items: [{ timestamp: "2026-04-08T09:45:57Z", message: "edge log", fields: {} }] });
    }
    return Response.json({ count: 0, items: [] });
  });
  vi.stubGlobal("fetch", fetcher);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("keeps log bounds fixed across unrelated refreshes and reapplies a shared preset", async () => {
  render(page());
  await tick();
  const shared = screen.getByLabelText(/Shared observation window/);
  fireEvent.change(shared, { target: { value: "1h" } });
  fireEvent.change(screen.getByLabelText("Service log window mode"), { target: { value: "15m" } });
  await tick();
  expect(shared).toHaveValue("");
  expect(screen.getByText("edge log")).toBeInTheDocument();
  const previous = (screen.getByLabelText("Service log to") as HTMLInputElement).value;
  const reads = urls("logs").length;
  await tick(10000);
  expect(urls("logs")).toHaveLength(reads);
  expect(screen.getByLabelText("Service log to")).toHaveValue(previous);
  expect(screen.getByText("edge log")).toBeInTheDocument();
  fireEvent.change(shared, { target: { value: "1h" } });
  await tick();
  expect(screen.getByLabelText("Service log window mode")).toHaveValue("1h");
  expect(screen.getByLabelText("Service log to")).not.toHaveValue(previous);
  expect(urls("logs")).toHaveLength(reads + 1);
});

it("settles discovery after StrictMode replays a cached service mount", async () => {
  render(<StrictMode>{page()}</StrictMode>);
  await tick();
  expect(screen.getByText("Selected pods: alpha")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reload Pods" })).toBeEnabled();
});

it("tracks configuration changes independently and skips logs without a provider", async () => {
  service.log_config = null;
  pods.push("beta");
  const view = render(page());
  await tick();
  fireEvent.click(screen.getByRole("button", { name: /beta/ }));
  await tick();
  expect(urls("logs")).toHaveLength(0);
  const metricReads = urls("metrics").length;
  service.log_config = logs;
  view.rerender(page());
  await tick();
  expect(screen.getByText("Selected pods: alpha")).toBeInTheDocument();
  expect(urls("logs").map(url => url.searchParams.get("pod"))).toEqual(["alpha"]);
  expect(urls("metrics")).toHaveLength(metricReads);
  service.log_config = { ...logs, service_selector_labels: { app: "replacement" } };
  view.rerender(page());
  await tick();
  expect(urls("logs")).toHaveLength(2);
  service.metrics_config = { ...metrics, namespace: "staging" };
  pods = ["replacement"];
  view.rerender(page());
  await tick();
  expect(screen.getByText("Selected pods: replacement")).toBeInTheDocument();
  expect(urls("metrics").length).toBeGreaterThan(metricReads);
  expect(urls("logs").pop()?.searchParams.get("pod")).toBe("replacement");
  const total = requests.length;
  service.metrics_config = { ...service.metrics_config };
  view.rerender(page());
  await tick();
  expect(requests).toHaveLength(total);
  service.metrics_config = null;
  view.rerender(page());
  await tick();
  expect(urls("logs").pop()?.searchParams.has("pod")).toBe(false);
  expect(screen.getByRole("button", { name: "Reload Pods" })).toBeDisabled();
});

it("uses current filters when a background poll completes after a window change", async () => {
  render(page());
  await tick();
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  await tick(10000);
  fireEvent.change(screen.getByLabelText("Service log text filter"), { target: { value: "needle" } });
  fireEvent.change(screen.getByLabelText("Service log source"), { target: { value: "api" } });
  fireEvent.change(screen.getByLabelText("Service log window mode"), { target: { value: "1h" } });
  fireEvent.change(screen.getByLabelText("Pod metrics window mode"), { target: { value: "1w" } });
  await tick();
  await act(async () => finish(Response.json({
    service_id: "worker", count: 2, pods: [{ name: "alpha" }, { name: "beta" }],
  })));
  const logQuery = urls("logs").find(url => url.searchParams.get("pod") === "beta")!.searchParams;
  expect(logQuery.get("query")).toBe("needle");
  expect(logQuery.get("source")).toBe("api");
  expect(Date.parse(logQuery.get("to")!) - Date.parse(logQuery.get("from")!)).toBe(3600000);
  const chart = urls("metrics").find(url => url.searchParams.get("pod") === "beta")!.searchParams;
  expect(chart.get("step")).toBe("3600");
  expect(Date.parse(chart.get("to")!) - Date.parse(chart.get("from")!)).toBe(7 * 86400000);
});

it("discards late chart responses on empty discovery and restores the selection", async () => {
  render(page());
  await tick();
  let finish!: (response: Response) => void;
  fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByRole("button", { name: "Reload Charts" }));
  pods = [];
  await tick(10000);
  expect(screen.getByText("No current pods matched this service selector.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reload Charts" })).toBeEnabled();
  await act(async () => finish(Response.json({ warnings: ["stale chart"], series: [] })));
  expect(screen.queryByText("stale chart")).not.toBeInTheDocument();
  const reads = urls("metrics").length;
  pods = ["alpha"];
  await tick(10000);
  expect(screen.getByText("Selected pods: alpha")).toBeInTheDocument();
  expect(urls("metrics")).toHaveLength(reads + 1);
});
