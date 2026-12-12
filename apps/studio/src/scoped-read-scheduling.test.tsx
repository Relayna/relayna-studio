import { act, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { FailedTasksPage } from "./pages/FailedTasksPage";
import { TaskSearchPage } from "./pages/TaskSearchPage";

const reads = vi.hoisted(() => ({ searchTasks: vi.fn(), fetchFailedTasks: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
  ...await importOriginal<typeof import("./api")>(),
  ...reads,
  fetchFailedTaskEmailSettings: async () => ({ configured: false, batch_wait_seconds: 0 }),
}));
vi.mock("./auth-context", () => ({
  useStudioAuth: () => ({ isAdmin: false, user: { email: "test@example.test" } }),
}));
vi.mock("./services-context", () => {
  const services = [
    ...Array.from({ length: 12 }, (_, i) => ({ service_id: "prod-" + i, environment: "prod", status: "registered" })),
    { service_id: "stage-api", environment: "stage", status: "registered" },
  ];
  const servicesById = new Map(services.map((service) => [service.service_id, service]));
  return { useStudioServices: () => ({ services, servicesById, loading: false, error: null, updatedAt: null }) };
});

describe("changing the environment during a scoped read", () => {
  it.each([
    { page: "task search", Page: TaskSearchPage, read: reads.searchTasks },
    { page: "failed tasks", Page: FailedTasksPage, read: reads.fetchFailedTasks },
  ])("stops starting services and following old cursors on $page", async ({ Page, read }) => {
    let release!: () => void;
    const waiting = new Promise<void>((resolve) => { release = resolve; });
    read.mockImplementation(async ({ service_id }: { service_id: string }) => {
      if (service_id === "stage-api") throw new Error("Stage unavailable");
      await waiting;
      return { items: [{ service_id, task_id: "old", failure_id: "old" }], next_cursor: "more-old-data" };
    });
    render(
      <MemoryRouter initialEntries={["/?environment=prod&task_id=old"]}>
        <Link to="/?environment=stage&task_id=fresh">Switch environment</Link>
        <Page />
      </MemoryRouter>,
    );
    expect(read).toHaveBeenCalledTimes(4);
    fireEvent.click(screen.getByText("Switch environment"));
    expect(await screen.findByText(/stage-api: Stage unavailable/)).toBeInTheDocument();
    await act(async () => { release(); });
    expect(read.mock.calls.map(([query]) => query.service_id)).toEqual(["prod-0", "prod-1", "prod-2", "prod-3", "stage-api"]);
    expect(screen.getByText(/stage-api: Stage unavailable/)).toBeInTheDocument();
  });
});
