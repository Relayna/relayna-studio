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
