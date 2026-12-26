import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { setStudioCsrfToken } from "./api";
import { TaskActions } from "./task-actions";
import type { StudioTaskDetail } from "./types";

const role = { isAdmin: true };
vi.mock("./auth-context", () => ({ useStudioAuth: () => role }));

function task(id = "current", expires = 60000) {
  const identity = { service_id: "reports", task_id: "t" };
  const question = { id: "q", prompt: "Ship order?", expires_at: new Date(Date.now() + expires).toISOString() };
  const event = { event_id: id, status: "waiting_for_approval",
    meta: { interaction: { question, revision: 0, allowed_actions: ["approve"] } } };
  return {
    ...identity, task_ref: { ...identity, parent_refs: [], child_refs: [] },
    service: { service_id: "reports", name: "Reports", base_url: "https://example.test", tags: [],
      environment: "test", auth_mode: "internal_network", status: "healthy" },
    history: { ...identity, count: 1, events: [event] }, latest_status: { ...identity, event: structuredClone(event) },
    joined_refs: [], join_warnings: [], errors: [],
  } satisfies StudioTaskDetail;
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
  const fetch = mock(json({ ...options, question_prompt: "Ship order?" }), json({ detail: "State changed" }, status));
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
  expect(fetch.mock.calls[0][0]).toBe("/studio/tasks/reports/t/actions?include_prompt=true");
  const [url, init] = fetch.mock.calls[1];
  expect(url).toBe("/studio/tasks/reports/t/actions");
  expect(init.method).toBe("POST");
  expect(init.headers.get("X-CSRF-Token")).toBe("csrf");
  expect(JSON.parse(init.body)).toStrictEqual({
    action, event_id: "current", question_id: "q", revision: 0, confirm_task_id: "t",
    ...(action === "cancel" ? {} : { question_prompt: "Ship order?" }),
  });
});

it.each([
  ["changed prompt", { question: { prompt: "Refund order?" } }],
  ["missing prompt", { question: { prompt: undefined } }],
  ["changed deadline", { question: { expires_at: "2099-01-01T00:00:00Z" } }],
  ["changed ID", { question: { id: "other" } }],
  ["changed revision", { revision: 1 }],
  ["missing allowed actions", { allowed_actions: undefined }],
  ["denied approval", { allowed_actions: ["answer"] }],
] as const)("withholds decisions for a same-ID replay with %s", async (_, changes) => {
  const detail = task();
  const { interaction } = detail.latest_status.event.meta;
  if ("question" in changes) Object.assign(interaction.question, changes.question);
  else Object.assign(interaction, changes);
  mock(json(options));
  await act(async () => { render(<TaskActions detail={detail} />); });
  expect(screen.queryByText("Approve")).toBeNull();
  expect(screen.queryByText("Deny")).toBeNull();
});

it("requires scoped approval requests on both reads even when the preview allows approval", async () => {
  const fetch = mock(json(options));
  const detail = task();
  const latest = detail.latest_status;
  const { rerender } = render(<TaskActions detail={{ ...detail, latest_status: { ...latest, task_id: "other" } }} />);
  rerender(<TaskActions detail={{ ...detail, latest_status: { ...latest, event: { ...latest.event, status: "running" } } }} />);
  expect(fetch).not.toHaveBeenCalled();
  const missing = { ...latest, event: { ...latest.event, meta: undefined } };
  await act(async () => rerender(<TaskActions detail={{ ...detail, latest_status: missing }} />));
  expect(screen.queryByText("Approve")).toBeNull();
  expect(screen.queryByText("Deny")).toBeNull();
});

it("rejects a conflicting live preview without withdrawing separately granted cancellation", async () => {
  mock(json({ ...options, question_prompt: "Refund order?" }));
  render(<TaskActions detail={task()} />);
  expect(await screen.findByText("Request cancellation")).toBeVisible();
  expect(screen.queryByText("Approve")).toBeNull();
  expect(screen.queryByText("Deny")).toBeNull();
});

it.each([
  ["waiting_for_approval", undefined],
  ["waiting_for_approval", ["approve", "answer"]],
  ["waiting_for_input", ["answer"]],
  ["running", ["approve"]],
] as const)("keeps cancellation independent when both reads report %s with actions %j", async (status, allowed_actions) => {
  const detail = task();
  for (const event of [detail.latest_status.event, detail.history.events[0]]) {
    event.status = status;
    Object.assign(event.meta.interaction, { allowed_actions });
  }
  mock(json(options));
  render(<TaskActions detail={detail} />);
  expect(await screen.findByText("Request cancellation")).toBeVisible();
  expect(screen.queryByText("Approve")).toBeNull();
  expect(screen.queryByText("Deny")).toBeNull();
});

it("resets a typed confirmation if both copies change under the same cursor on a legacy server", async () => {
  const fetch = mock(json(options), json(options));
  const detail = task();
  const { rerender } = render(<TaskActions detail={detail} />);
  fireEvent.click(await screen.findByText("Approve"));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "t" } });
  expect(screen.getByText("Confirm · Approve")).toBeEnabled();
  const changed = structuredClone(detail);
  changed.latest_status.event.meta.interaction.question.prompt = "Refund order?";
  changed.history.events[0] = changed.latest_status.event;
  rerender(<TaskActions detail={changed} />);
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(await screen.findByText("Approve"));
  expect(screen.getByText("Refund order?")).toBeVisible();
  expect(screen.getByText("Confirm · Approve")).toBeDisabled();
  expect(fetch).toHaveBeenCalledTimes(2);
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
