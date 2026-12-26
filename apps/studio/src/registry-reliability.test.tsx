import { act, fireEvent, render, screen } from "@testing-library/react";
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
