import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

function mount(path: string, registry: () => Response | Promise<Response>) {
  window.history.replaceState({}, "", path);
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/studio/auth/session") {
      return Response.json({ user: { display_name: "Reader", status: "active", role: "readonly" } });
    }
    if (url === "/studio/services") return registry();
    return Response.json({ count: 0, items: [] });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<App />);
  return fetcher;
}

const unavailable = () => Response.json({ detail: "Registry unreachable" }, { status: 503 });
const empty = () => Response.json({ services: [] });

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Registry availability", () => {
  it("waits for a successful registry read before showing counts or an all-clear", async () => {
    const registry = vi.fn(empty).mockImplementationOnce(unavailable);
    mount("/", registry);
    expect(await screen.findByRole("alert")).toHaveTextContent("Service health unavailable");
    expect(screen.queryByText("Scoped services")).not.toBeInTheDocument();
    expect(screen.queryByText("No active service incidents")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry registry" }));
    await screen.findByText("No active service incidents");
    expect(screen.getAllByText("0")).toHaveLength(4);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the successful snapshot marked stale after a background refresh fails", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const registry = vi.fn(unavailable).mockImplementationOnce(() =>
      Response.json({ services: [{ service_id: "orders", name: "Orders", environment: "prod", health: { overall_status: "healthy" } }] }),
    );
    mount("/", registry);
    await screen.findByText("No active service incidents");
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(await screen.findByRole("alert")).toHaveTextContent("Showing the last successful registry refresh");
    expect(screen.getAllByText("1")).toHaveLength(2);
    expect(screen.queryByText("No active service incidents")).not.toBeInTheDocument();
  });

  it("previews incidents in registry order and expands only the selected environment", async () => {
    const incidents = Array.from({ length: 51 }, (_, index) => ({
      service_id: `svc/${index}`,
      name: `Service ${index}`,
      environment: "prod",
      health: { overall_status: ["degraded", "stale", "unreachable"][index % 3] },
    }));
    mount("/?environment=prod", () => Response.json({ services: [
      { ...incidents[0], service_id: "dev", name: "Development", environment: "dev" },
      { service_id: "healthy", environment: "prod", health: { overall_status: "healthy" } },
      { service_id: "unknown", environment: "prod" },
      ...incidents,
    ] }));

    await screen.findByText("Service 0");
    expect(screen.getByRole("status")).toHaveTextContent("Showing 50 of 51 incidents");
    expect(within(screen.getByText("Scoped services").closest("article")!).getByText("53")).toBeInTheDocument();
    expect(within(screen.getByText("Needs attention").closest("article")!).getByText("51")).toBeInTheDocument();
    expect(screen.getAllByText("Open service")).toHaveLength(50);
    expect(screen.queryByText("Service 50")).not.toBeInTheDocument();
    expect(screen.queryByText("Development")).not.toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: "Show all incidents", expanded: false });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("status")).toHaveTextContent("Showing 51 of 51 incidents");
    expect(screen.getAllByText("Open service")[50]).toHaveAttribute("href", "/services/svc%2F50?environment=prod");
    fireEvent.click(screen.getByRole("button", { name: "Show first 50 incidents" }));
    expect(screen.queryByText("Service 50")).not.toBeInTheDocument();

    fireEvent.click(toggle);
    fireEvent.change(screen.getByLabelText("Environment"), { target: { value: "" } });
    expect(screen.getByRole("status")).toHaveTextContent("Showing 50 of 52 incidents");
    expect(screen.getAllByText("Open service")[0]).toHaveAttribute("href", "/services/dev");
    expect(screen.queryByText("Service 49")).not.toBeInTheDocument();
  });

  it("keeps expanded incidents on a failed refresh and updates the list after retry", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const services = Array.from({ length: 51 }, (_, index) => ({
      service_id: `api-${index}`,
      name: `API ${index}`,
      environment: "prod",
      health: { overall_status: "unreachable" },
    }));
    const registry = vi.fn(() => Response.json({ services: services.slice(1) }))
      .mockImplementationOnce(() => Response.json({ services }))
      .mockImplementationOnce(unavailable);
    mount("/", registry);
    fireEvent.click(await screen.findByRole("button", { name: "Show all incidents" }));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(await screen.findByRole("alert")).toHaveTextContent("Service health may be stale");
    expect(screen.getByText("API 50")).toBeInTheDocument();
    expect(screen.getAllByText("Open service")).toHaveLength(51);

    fireEvent.click(screen.getByRole("button", { name: "Retry registry" }));
    await screen.findAllByText("50");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("API 0")).not.toBeInTheDocument();
    expect(screen.getAllByText("Open service")).toHaveLength(50);
    expect(screen.queryByRole("button", { name: /Show .* incidents/ })).not.toBeInTheDocument();
  });

  it.each(["/tasks/search?environment=prod&task_id=abc", "/failed-tasks?environment=prod"])(
    "blocks false empty results at %s and recovers after retry",
    async (url) => {
      const registry = vi.fn(empty).mockImplementationOnce(unavailable);
      const fetcher = mount(url, registry);
      expect(await screen.findByRole("alert")).toHaveTextContent("Cannot determine which services");
      expect(screen.queryByText(/No retained task matches|No failed tasks matched/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Retry registry" }));
      await screen.findByText(/No retained task matches|No failed tasks matched/);
      const paths = fetcher.mock.calls.map(([input]) => new URL(String(input), window.location.href).pathname);
      expect(paths).not.toContain("/studio/tasks/search");
      expect(paths).not.toContain("/studio/failed-tasks");
    },
  );

  it("keeps the registration prompt hidden when the registry is unavailable", async () => {
    const registry = vi.fn(empty).mockImplementationOnce(unavailable);
    mount("/services", registry);
    await screen.findByText("Registry unreachable");
    expect(screen.queryByText("No services registered")).not.toBeInTheDocument();
    expect(screen.queryByText("0")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Registry unreachable");
    fireEvent.click(screen.getByRole("button", { name: "Reload List" }));
    await screen.findByText("No services registered");
    expect(screen.getAllByText("0").length).toBeGreaterThanOrEqual(4);
  });

  it("distinguishes an empty environment from an empty registry", async () => {
    mount("/services?environment=prod", () =>
      Response.json({ services: [{ service_id: "orders", name: "Orders", environment: "test" }] }),
    );
    await screen.findByText(/No services in this environment/);
    expect(screen.queryByText("No services registered")).not.toBeInTheDocument();
  });
});
