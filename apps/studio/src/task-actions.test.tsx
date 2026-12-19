import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { setStudioCsrfToken } from "./api";
import { TaskActions } from "./task-actions";
import type { StudioTaskDetail } from "./types";

const role = { isAdmin: true };
vi.mock("./auth-context", () => ({ useStudioAuth: () => role }));

function task(id = "current", expires = 60000): StudioTaskDetail {
  const identity = { service_id: "reports", task_id: "t" };
  const question = { id: "q", prompt: "Ship order?", expires_at: new Date(Date.now() + expires).toISOString() };
  const event = { event_id: id, status: "waiting_for_approval",
    meta: { interaction: { question, revision: 0, allowed_actions: ["approve"] } } };
  return {
    ...identity, task_ref: { ...identity, parent_refs: [], child_refs: [] },
    service: { service_id: "reports", name: "Reports", base_url: "https://example.test", tags: [],
      environment: "test", auth_mode: "internal_network", status: "healthy" },
    history: { ...identity, count: 1, events: [event] }, latest_status: { ...identity, event },
    joined_refs: [], join_warnings: [], errors: [],
  };
}
const options = { actions: ["approve", "deny", "cancel"], event_id: "current", question_id: "q", revision: 0 };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });

function mock(preview: Response, submission?: Response) {
  const fetch = vi.fn().mockResolvedValueOnce(preview).mockResolvedValueOnce(submission);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => { role.isAdmin = true; setStudioCsrfToken(null); vi.unstubAllGlobals(); vi.useRealTimers(); });

it.each([
  ["Approve", "approve", 202, /Command received/],
  ["Deny", "deny", 409, /State changed/],
  ["Request cancellation", "cancel", 502, /Do not repeat/],
] as const)("requires a fresh challenge and CSRF for %s", async (label, action, status, message) => {
  setStudioCsrfToken("csrf");
  const fetch = mock(json(options), json({ detail: "State changed" }, status));
  render(<TaskActions detail={task()} />);
  const button = await screen.findByRole("button", { name: label });
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Go back"));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  const dialog = within(screen.getByRole("dialog"));
  const confirm = dialog.getByRole("button", { name: "Confirm · " + label });
  expect(confirm).toBeDisabled();
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "t" } });
  fireEvent.click(confirm);
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
  const [url, init] = fetch.mock.calls[1];
  expect(url).toBe("/studio/tasks/reports/t/actions");
  expect(init.method).toBe("POST");
  expect(init.headers.get("X-CSRF-Token")).toBe("csrf");
  expect(JSON.parse(init.body)).toEqual({ action, event_id: "current", question_id: "q", revision: 0, confirm_task_id: "t" });
});

it("hides controls without active authority, matching replay or matching state", async () => {
  const fetch = mock(json(options));
  role.isAdmin = false;
  const { rerender } = render(<TaskActions detail={task()} />);
  role.isAdmin = true;
  rerender(<TaskActions detail={{ ...task(), history: null }} />);
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => rerender(<TaskActions detail={task("new")} />));
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button")).toBeNull();
});

it("withdraws both decision buttons and dismisses confirmation on expiry", async () => {
  vi.useFakeTimers();
  mock(json(options));
  await act(async () => { render(<TaskActions detail={task("current", 1000)} />); });
  fireEvent.click(screen.getByText("Approve"));
  expect(screen.getByRole("dialog")).toBeVisible();
  act(() => vi.advanceTimersByTime(1001));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByText("Deny")).toBeNull();
});

it("shows only a notice on a previous attempt or a denied lookup", async () => {
  mock(json({ attempted: true }), json({}, 403));
  const { rerender } = render(<TaskActions detail={task()} />);
  expect(await screen.findByText(/already attempted/)).toBeVisible();
  rerender(<TaskActions detail={task("other")} />);
  expect(await screen.findByText(/controls unavailable/)).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});
