import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BrowserRouter } from "react-router-dom";
import { StudioAuthProvider } from "../auth-context";
import { StudioServicesProvider } from "../services-context";
import { ServicesPage } from "./ServicesPage";

function workers(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    service_id: `worker-${index}`,
    name: `Worker ${index}`,
    environment: "dev",
    status: index === 50 ? "disabled" : "registered",
    tags: [],
    auth_mode: "internal_network",
    base_url: `https://worker-${index}.example.test`,
  }));
}

function mount(services: ReturnType<typeof workers>, role = "readonly") {
  window.history.replaceState({}, "", "/services?environment=dev&service_id=worker-50");
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/studio/auth/session") return Response.json({ user: { display_name: "Test", status: "active", role } });
    if (url === "/studio/services") return Response.json({ services });
    if (url === "/studio/admin/observability-profiles") return Response.json({ profiles: [] });
    if (init?.method === "PATCH" && url === "/studio/services/worker-0") {
      return Response.json({ ...services[0], ...JSON.parse(String(init.body)) });
    }
    if (init?.method === "DELETE" && url === "/studio/services/worker-50") services.splice(50, 1);
    return Response.json({ items: [] });
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <StudioAuthProvider>
      <BrowserRouter>
        <StudioServicesProvider>
          <ServicesPage />
        </StudioServicesProvider>
      </BrowserRouter>
    </StudioAuthProvider>,
  );
  return fetcher;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

it("bounds both layouts while keeping full scoped counts and read-only links", async () => {
  const fetcher = mount(workers(51));
  const pager = within(await screen.findByRole("navigation", { name: "Registered services pages" }));
  expect(pager.getByRole("status")).toHaveTextContent("1–25 of 51");
  expect(pager.getByText("Previous")).toBeDisabled();
  expect(screen.getByText("Services", { selector: ".studio-metric-card *" }).parentElement).toHaveTextContent("51");
  expect(screen.getByText("Disabled", { selector: ".studio-metric-card *" }).parentElement).toHaveTextContent("1");
  expect(document.querySelectorAll("tbody tr")).toHaveLength(25);
  expect(document.querySelectorAll(".studio-list-card")).toHaveLength(25);
  expect(screen.queryByText("Worker 50")).not.toBeInTheDocument();

  fireEvent.click(pager.getByText("Next"));
  expect(screen.getAllByText("Worker 25")).toHaveLength(2);
  fireEvent.click(pager.getByText("Last"));
  expect(pager.getByRole("status")).toHaveTextContent("51–51 of 51");
  expect(pager.getByText("Next")).toBeDisabled();
  expect(screen.getAllByText("Worker 50")).toHaveLength(2);
  expect(screen.getByLabelText("View worker-50")).toHaveAttribute("href", "/services/worker-50?environment=dev");
  expect(screen.queryByText("Edit")).not.toBeInTheDocument();
  expect(screen.queryByText("New Service")).not.toBeInTheDocument();
  expect(window.location.search).toBe("?environment=dev&service_id=worker-50");
  expect(fetcher.mock.calls.filter(([path]) => path === "/studio/services")).toHaveLength(1);

  fireEvent.click(pager.getByText("Previous"));
  expect(pager.getByRole("status")).toHaveFocus();
  expect(pager.getByRole("status")).toHaveTextContent("26–50 of 51");
  fireEvent.click(pager.getByText("First"));
  expect(pager.getByText("First")).toBeDisabled();
});

it("leaves server search independent and resets the page on Clear or environment change", async () => {
  const services = workers(27);
  services[26].environment = "prod";
  const fetcher = mount(services);
  const pager = within(await screen.findByRole("navigation", { name: "Registered services pages" }));
  fireEvent.click(screen.getByText("Next page"));
  fireEvent.click(screen.getByText("Search Services"));
  await screen.findByText("No matching services found.");
  expect(fetcher.mock.calls.some(([path]) => path === "/studio/services/search?environment=dev&limit=25")).toBe(true);
  expect(pager.getByRole("status")).toHaveTextContent("26–26 of 26");
  fireEvent.click(screen.getByText("Clear"));
  expect(pager.getByRole("status")).toHaveTextContent("1–25 of 26");

  fireEvent.click(pager.getByText("Last"));
  fireEvent.click(screen.getByText("More filters"));
  fireEvent.change(screen.getByLabelText("Environment"), { target: { value: "" } });
  await screen.findByText(/1–25 of 27/);
});

it.each(["dev", "qa & ops"])("keeps scoped edits in the saved environment %s", async (environment) => {
  mount(workers(1), "admin");
  fireEvent.click(await screen.findByLabelText("Edit worker-0"));
  const editor = screen.getByLabelText("Service id").closest("form")!;
  fireEvent.change(within(editor).getByLabelText("Environment"), { target: { value: environment } });
  fireEvent.click(screen.getByText("Save Service"));
  await screen.findByText("Updated service 'worker-0'.");
  expect(window.location.pathname).toBe("/services/worker-0");
  expect(new URLSearchParams(window.location.search).get("environment")).toBe(environment);
});

it("clamps the page after deletion and keeps the admin editor tied to its service", async () => {
  const services = workers(51);
  const fetcher = mount(services, "admin");
  const pager = within(await screen.findByRole("navigation", { name: "Registered services pages" }));
  fireEvent.click(pager.getByText("Last"));
  fireEvent.click(screen.getByLabelText("Edit worker-50"));
  expect(screen.getByLabelText("Service id")).toHaveValue("worker-50");
  fireEvent.click(screen.getByText("Delete Service"));
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "worker-50" } });
  fireEvent.click(dialog.getByRole("button", { name: "Delete Service" }));
  await screen.findByText(/26–50 of 50/);
  expect(fetcher.mock.calls.some(([path, init]) => path === "/studio/services/worker-50" && init?.method === "DELETE")).toBe(true);
  expect(screen.getAllByText("Worker 49")).toHaveLength(2);
});

it("hides controls for 25 services and stays on the clamped page after growth", async () => {
  const services = workers(51);
  mount(services);
  fireEvent.click(await screen.findByText("Last"));
  fireEvent.click(screen.getByText("Previous page"));
  services.splice(25);
  fireEvent.click(screen.getByText("Reload List"));
  await screen.findAllByText("Worker 0");
  expect(screen.queryByRole("navigation", { name: "Registered services pages" })).not.toBeInTheDocument();
  services.push(...workers(51).slice(25));
  fireEvent.click(screen.getByText("Reload List"));
  await screen.findByText(/1–25 of 51/);
});

it("keeps the full export count and drops search failures on an environment change", async () => {
  const services = workers(2);
  services[1].environment = "prod";
  const fetcher = mount(services);
  await screen.findAllByText("Worker 0");
  fireEvent.click(screen.getByText("Service setup"));
  expect(screen.getByText("Services", { selector: ".studio-metric-card *" }).parentElement).toHaveTextContent("1");
  expect(screen.getByText("Exportable").parentElement).toHaveTextContent("2");
  expect(screen.getByText("Open Export")).toHaveAttribute("href", "/studio/gateway/services");
  fetcher.mockResolvedValueOnce(Response.json({ detail: "Dev search failed" }, { status: 503 }));
  fireEvent.click(screen.getByText("Search Services"));
  await screen.findByText("Dev search failed");
  fireEvent.click(screen.getByText("More filters"));
  fireEvent.change(screen.getByLabelText("Environment"), { target: { value: "prod" } });
  await screen.findAllByText("Worker 1");
  expect(screen.queryByText("Dev search failed")).not.toBeInTheDocument();
});

it("shows only the pending operation and keeps a failed refresh visible after deletion", async () => {
  const fetcher = mount(workers(1), "admin");
  fireEvent.click(await screen.findByLabelText("Edit worker-0"));
  expect(screen.getByLabelText("Service id")).toBeDisabled();
  expect(screen.getByLabelText("Step seconds")).toHaveAttribute("inputmode", "numeric");
  expect(screen.getByLabelText("Task padding seconds")).toHaveAttribute("inputmode", "numeric");
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Edited" } });
  fetcher.mockResolvedValueOnce(Response.json({ detail: "Save denied" }, { status: 403 }));
  fireEvent.click(screen.getByText("Save Service"));
  expect(screen.getByText("Saving...")).toBeDisabled();
  expect(screen.getByText("Delete Service")).toBeDisabled();
  await screen.findByText("Save denied", { selector: ".studio-inventory *" });
  fireEvent.click(screen.getByText("Dismiss"));
  expect(screen.getByLabelText("Name")).toHaveValue("Edited");
  fireEvent.click(screen.getByText("Delete Service"));
  const dialog = within(screen.getByRole("dialog"));
  const confirm = dialog.getByRole("button", { name: "Delete Service" });
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "worker-1" } });
  expect(confirm).toBeDisabled();
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "worker-0" } });
  fetcher.mockResolvedValueOnce(Response.json({})).mockResolvedValueOnce(Response.json({ detail: "List offline" }, { status: 503 }));
  fireEvent.click(confirm);
  expect(screen.getByText("Deleting...")).toBeDisabled();
  expect(screen.getByText("Save Service")).toBeDisabled();
  await screen.findByText("List offline");
  expect(screen.getByText("Deleted service 'worker-0'.")).toBeInTheDocument();
  expect(screen.getByLabelText("Service id")).toHaveValue("");
  expect(screen.getByRole("alert")).toHaveTextContent("List offline");
  expect(screen.getAllByText("Worker 0")).toHaveLength(2);
});
