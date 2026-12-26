import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FailedTasksPage } from "./FailedTasksPage";

const api = vi.hoisted(() => ({
  fetchFailedTaskEmailSettings: vi.fn().mockResolvedValue({
    configured: false, enabled: false, batch_wait_seconds: 172800, max_batch_wait_seconds: 604800, receivers: [],
  }),
  fetchFailedTasks: vi.fn(),
  fetchFailedTaskDetail: vi.fn(),
  markFailedTaskInvestigated: vi.fn(),
  retryFailedTask: vi.fn(),
}));
vi.mock("../api", () => api);
const auth = { isAdmin: true, user: { email: "admin@example.test" } };
vi.mock("../auth-context", () => ({
  useStudioAuth: () => auth,
}));
const payments = {
  service_id: "payments", environment: "prod", status: "healthy", auth_mode: "internal_network",
  capabilities: { supported_routes: ["failed_tasks.detail", "failed_tasks.investigate", "failed_tasks.retry", "failed_tasks.delete"] },
};
vi.mock("../services-context", () => ({
  useStudioServices: () => ({
    services: [payments],
    servicesById: new Map([["payments", payments]]),
  }),
}));

function failure(id: string) {
  return {
    service_id: "payments", task_id: "task-" + id, failure_id: id, queue_name: "capture",
    status: "DLQ", payload_available: true, investigation_status: "unreviewed", retry_status: "not_retried",
  };
}

function mount(path = "/failed-tasks") {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  return render(<MemoryRouter initialEntries={[path]}><FailedTasksPage /></MemoryRouter>);
}

const view = () => screen.findAllByRole("button", { name: /^View/ });
const apply = () => fireEvent.click(screen.getByRole("button", { name: "Apply Filters" }));

afterEach(() => {
  auth.isAdmin = true;
  payments.status = "healthy";
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it("disables notification controls when email delivery is not configured", async () => {
  api.fetchFailedTasks.mockResolvedValueOnce({ items: [] });
  mount();
  fireEvent.click(screen.getByText("Email notification settings"));
  expect(await screen.findByText("Not configured")).toBeVisible();
  expect(screen.getByRole("checkbox", { name: "Enabled" })).toBeDisabled();
});

it("keeps failures available when email settings cannot load", async () => {
  api.fetchFailedTaskEmailSettings.mockRejectedValueOnce(new Error("Notification settings unavailable"));
  api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] });
  mount();
  expect(await screen.findByText("Notification settings unavailable")).toBeVisible();
  expect(await screen.findByRole("button", { name: "View payments failure A" })).toBeEnabled();
  expect(screen.queryByText("Not configured")).not.toBeInTheDocument();
});

describe("Failed task identity", () => {
  it("reviews only the checked pair when a disabled row has the same colon-joined ID", async () => {
    const chosen = failure("api:timeout");
    const denied = { ...failure("timeout"), service_id: "payments:api" };
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [chosen, denied] }).mockResolvedValueOnce({ items: [] });
    mount();
    fireEvent.click(await screen.findByLabelText("Select api:timeout"));
    expect(screen.getByLabelText("Select timeout")).toBeDisabled();
    expect(screen.getByLabelText("Select timeout")).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Mark selected investigated (1/20)" }));
    await screen.findByText("Reviewed 1 failures.");
    expect(api.markFailedTaskInvestigated).toHaveBeenCalledTimes(1);
    expect(api.markFailedTaskInvestigated).toHaveBeenCalledWith("payments", "api:timeout", { investigated_by: "admin@example.test" });
  });

  it("moves focus to the matching evidence and restores the exact trigger on dismiss", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A"), failure("B")] });
    api.fetchFailedTaskDetail.mockResolvedValue(failure("B"));
    mount();
    const [first, second] = await view();
    expect(second).toHaveAccessibleName("View payments failure B");
    for (const dismiss of ["Close", "Escape"]) {
      fireEvent.click(second);
      const panel = await screen.findByRole("region", { name: "Failure B on payments" });
      expect(panel).toHaveFocus();
      expect(first).toHaveAttribute("aria-pressed", "false");
      expect(second).toHaveAttribute("aria-pressed", "true");
      if (dismiss === "Close") fireEvent.click(screen.getByRole("button", { name: "Close" }));
      else fireEvent.keyDown(screen.getByLabelText("Investigation note"), { key: "Escape" });
      expect(panel).not.toBeInTheDocument();
      expect(second).toHaveFocus();
      expect(second).toHaveAttribute("aria-pressed", "false");
    }
  });

  it("blocks recovery when a service is missing or becomes disabled after selection", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A"), { ...failure("B"), service_id: "unknown" }] });
    mount();
    fireEvent.click(await screen.findByLabelText("Recover A"));
    expect(screen.getByRole("button", { name: /Prepare recovery/ })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Clear recovery selection" }));
    expect(screen.getByLabelText("Recover B")).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Recover A"));
    payments.status = "disabled";
    fireEvent.change(screen.getByPlaceholderText("Task id"), { target: { value: "test" } });
    expect(screen.getByLabelText("Recover A")).toBeDisabled();
    expect(screen.getByRole("button", { name: /Prepare recovery/ })).toBeDisabled();
  });

  it("skips email settings for readonly users and distinguishes previews from complete payloads", async () => {
    auth.isAdmin = false;
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] });
    api.fetchFailedTaskDetail.mockResolvedValueOnce({ ...failure("A"), input_preview: { truncated: true } });
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByRole("heading", { name: "Payload preview" });
    expect(screen.getByRole("button", { name: "Copy Payload" })).toBeDisabled();
    expect(screen.queryByLabelText("Recover A")).not.toBeInTheDocument();
    expect(api.fetchFailedTaskEmailSettings).not.toHaveBeenCalled();
  });

  it("caps global reads at the server limit", async () => {
    api.fetchFailedTasks.mockResolvedValue({ items: [failure("A")] });
    mount();
    await view();
    fireEvent.change(screen.getByLabelText("Page size"), { target: { value: "9999" } });
    apply();
    await view();
    expect(api.fetchFailedTasks).toHaveBeenLastCalledWith(expect.objectContaining({ limit: "200" }));
  });

  it("advances scoped pagination by one row for a negative page size", async () => {
    api.fetchFailedTasks.mockResolvedValue({ items: [failure("A"), failure("B")] });
    mount("/failed-tasks?environment=prod");
    await view();
    fireEvent.change(screen.getByLabelText("Page size"), { target: { value: "-1" } });
    apply();
    await screen.findByLabelText("Select A");
    expect(screen.queryByLabelText("Select B")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load Next Page" }));
    await screen.findByLabelText("Select B");
  });

  it("counts collapsed criteria and only offers bulk actions for a selection", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] });
    mount();
    await view();
    const toggle = screen.getByText("More filters");
    expect(toggle.closest("details")).not.toHaveAttribute("open");
    fireEvent.click(toggle);
    fireEvent.change(screen.getByLabelText("Queue"), { target: { value: "payments" } });
    fireEvent.click(toggle);
    expect(toggle).toHaveTextContent("More filters (1 set)");
    expect(screen.queryByText(/Mark selected investigated/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Select A"));
    expect(screen.getByText("Mark selected investigated (1/20)")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Select A"));
    expect(screen.queryByText(/Mark selected investigated/)).not.toBeInTheDocument();
  });

  it("revokes all actions and selections while replacing results, even on a failed read", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] }).mockRejectedValueOnce(new Error("List unavailable"));
    api.fetchFailedTaskDetail.mockResolvedValueOnce(failure("A"));
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByText("Failure Detail");
    fireEvent.click(screen.getByLabelText("Recover A"));
    fireEvent.click(screen.getByLabelText("Select A"));
    fireEvent.change(screen.getByPlaceholderText("Task id"), { target: { value: "task-B" } });
    apply();
    expect(screen.queryByText("Failure Detail")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Select A")).not.toBeInTheDocument();
    expect(screen.queryByText(/Prepare recovery \(1/)).not.toBeInTheDocument();
    await screen.findByText("List unavailable");
    expect(screen.queryByRole("button", { name: /^View/ })).not.toBeInTheDocument();
  });

  it.each([false, true])("ignores a late detail after filtering (rejected=%s)", async (rejected) => {
    let finish!: () => void;
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] }).mockResolvedValueOnce({ items: [failure("B")] });
    api.fetchFailedTaskDetail.mockImplementationOnce(() => new Promise((resolve, reject) => {
      finish = () => rejected ? reject(new Error("Late failure")) : resolve(failure("A"));
    })).mockResolvedValueOnce(failure("B"));
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByRole("status");
    fireEvent.change(screen.getByPlaceholderText("Task id"), { target: { value: "task-B" } });
    apply();
    fireEvent.click((await view())[0]);
    await screen.findByText("payments · task-B · B");
    await act(async () => finish());
    expect(screen.queryByText("Late failure")).not.toBeInTheDocument();
    expect(screen.getByText("payments · task-B · B")).toBeInTheDocument();
  });

  it("rejects evidence returned for a different service with the same failure id", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] });
    api.fetchFailedTaskDetail.mockResolvedValueOnce({ ...failure("A"), service_id: "different" });
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByText(/does not match the selected failure/);
    expect(screen.queryByText("Failure Detail")).not.toBeInTheDocument();
  });

  it("drops a detail absent from the refreshed list and never sends its private note in bulk", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A"), failure("B")] }).mockResolvedValueOnce({ items: [] });
    api.fetchFailedTaskDetail.mockResolvedValueOnce({ ...failure("A"), investigation_note: "Only A" });
    api.markFailedTaskInvestigated.mockResolvedValueOnce(failure("B"));
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByDisplayValue("Only A");
    fireEvent.click(screen.getByLabelText("Select B"));
    fireEvent.click(screen.getByRole("button", { name: /Mark selected investigated/ }));
    await screen.findByText("Reviewed 1 failures.");
    expect(api.markFailedTaskInvestigated).toHaveBeenCalledWith("payments", "B", { investigated_by: "admin@example.test" });
    expect(screen.queryByText("Failure Detail")).not.toBeInTheDocument();
  });

  it("does not revive an investigated failure that no longer matches the applied filters", async () => {
    api.fetchFailedTasks.mockResolvedValueOnce({ items: [failure("A")] }).mockResolvedValueOnce({ items: [failure("B")] });
    api.fetchFailedTaskDetail.mockResolvedValueOnce(failure("A"));
    api.markFailedTaskInvestigated.mockResolvedValueOnce({ ...failure("A"), investigation_status: "investigated" });
    mount();
    fireEvent.click((await view())[0]);
    await screen.findByText("Failure Detail");
    fireEvent.change(screen.getByPlaceholderText("Task id"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Mark Investigated" }));
    await screen.findByLabelText("Select B");
    expect(api.fetchFailedTasks).toHaveBeenLastCalledWith(expect.objectContaining({ task_id: "" }));
    expect(screen.queryByText("Failure Detail")).not.toBeInTheDocument();
  });

  it("does not offer another retry when the command succeeds but reading the evidence fails", async () => {
    api.fetchFailedTasks.mockResolvedValue({ items: [failure("A")] });
    api.fetchFailedTaskDetail.mockResolvedValueOnce(failure("A")).mockRejectedValueOnce(new Error("offline"));
    api.retryFailedTask.mockResolvedValueOnce({});
    mount();
    fireEvent.click((await view())[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.fetchFailedTasks).toHaveBeenCalledTimes(2));
    await screen.findByText(/Retry submitted/);
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});
