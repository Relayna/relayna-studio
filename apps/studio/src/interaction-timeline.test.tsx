import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { InteractionTimeline } from "./interaction-timeline";
import type { StudioTaskDetail } from "./types";

vi.mock("./services-context", () => ({
  useStudioServices: () => ({
    servicesById: new Map([
      ["intake", { service_id: "intake", environment: "demo" }],
      ["other", { service_id: "other", environment: "prod" }],
    ]),
  }),
}));

const identity = { service_id: "translation", task_id: "translate-2" };
const question = { id: "q1", prompt: "Which bank?", choices: ["Financial institution", "Riverbank"] };
const waiting = { status: "waiting_for_input", meta: { interaction: { revision: 0, question, allowed_actions: ["answer", "cancel"] } } };
const approval = { status: "waiting_for_approval", meta: { interaction: { revision: 1, question: { id: "q2", prompt: "Publish?" } } } };
const rejected = {
  status: "feedback",
  meta: { interaction: { revision: 0, action: "answer", interaction_id: "attempt-1", disposition: "rejected", reason: "Stale answer" } },
};

type Event = Record<string, unknown>;

function timeline(events: Event[], latest?: Event) {
  const detail: StudioTaskDetail = {
    ...identity,
    service: {
      service_id: "translation", environment: "demo", name: "Translation", base_url: "https://example.test",
      tags: [], auth_mode: "internal_network", status: "registered",
    },
    task_ref: { ...identity, parent_refs: [], child_refs: [] },
    history: { ...identity, count: events.length, events },
    latest_status: latest && { ...identity, event: latest },
    errors: [], joined_refs: [], join_warnings: [],
  };
  return (
    <MemoryRouter initialEntries={["/tasks/translation/translate-2?environment=demo"]}>
      <InteractionTimeline detail={detail} />
    </MemoryRouter>
  );
}

describe("task interaction evidence", () => {
  afterEach(() => vi.useRealTimers());

  it("preserves feedback order and revision zero, then closes the answered question on approval", () => {
    const { rerender } = render(timeline([waiting, rejected], rejected));
    expect(screen.getByText("Active")).toBeVisible();
    expect(screen.getAllByText("Revision 0")).toHaveLength(2);
    expect(screen.getByText("Stale answer")).toBeVisible();
    expect(screen.getByText("Interaction attempt-1")).toBeVisible();
    const choices = within(screen.getByRole("list", { name: "Choices" }));
    expect(choices.getByText("Financial institution")).toBeVisible();
    expect(choices.getByText("Riverbank")).toBeVisible();

    const applied = { status: "feedback", meta: { interaction: {
      revision: 1, action: "answer", interaction_id: "attempt-2", disposition: "applied",
    } } };
    rerender(timeline([waiting, rejected, applied], approval));
    const rows = Array.from(screen.getByRole("list", { name: /Interactions/ }).children);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent(/Approval request.*Active.*Revision 1.*Publish\?/);
    expect(rows[1]).toHaveTextContent(/answer.*Applied.*Revision 1.*Interaction attempt-2/);
    expect(rows[2]).toHaveTextContent(/answer.*Rejected.*Revision 0/);
    expect(rows[3]).toHaveTextContent(/Question.*Closed.*Revision 0.*Which bank\?/);
    expect(screen.getByText("Question q2")).toBeVisible();
  });

  it("distinguishes repeated rejections at one revision from stale or duplicate snapshots", () => {
    const first = { ...rejected, event_id: "event-a" };
    const second = { ...rejected, meta: { interaction: { ...rejected.meta.interaction, interaction_id: "attempt-2" } } };
    const { rerender } = render(timeline([waiting, first], second));
    expect(screen.getAllByText("Rejected")).toHaveLength(2);
    rerender(timeline([waiting, first, second], first));
    expect(screen.getAllByText("Rejected")).toHaveLength(2);
    rerender(timeline([approval], waiting));
    expect(screen.getByText("Publish?")).toBeVisible();
    expect(screen.queryByText("Which bank?")).toBeNull();
  });

  it("keeps a question when status omits metadata and never reopens it after completion", () => {
    const { rerender } = render(timeline([waiting], { status: "waiting_for_input" }));
    expect(screen.getByText("Active")).toBeVisible();
    rerender(timeline([waiting, { status: "completed" }], waiting));
    expect(screen.getByText("Closed")).toBeVisible();
    expect(screen.queryByText("Active")).toBeNull();
  });

  it.each(["completed", "failed", "cancelled", "finalizing", "paused", "revising", "running"])(
    "closes the earlier request when the latest status is %s without metadata", (status) => {
      render(timeline([waiting], { status }));
      expect(screen.getByText("Closed")).toBeVisible();
      expect(screen.queryByText("Active")).toBeNull();
    },
  );

  it("expires an open request without a reload and treats invalid deadlines as unknown", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-01T00:00:00Z"));
    const request = (expires_at: string) => ({
      ...waiting, meta: { interaction: { revision: 0, question: { ...question, expires_at } } },
    });
    const { rerender } = render(timeline([], request("2026-08-01T01:00:02+01:00")));
    expect(screen.getByText("Only the latest status is available.")).toBeVisible();
    expect(screen.getByText("Active")).toBeVisible();
    expect(screen.getByText(/Deadline/)).toBeVisible();
    act(() => vi.advanceTimersByTime(2000));
    expect(screen.getByText("Expired")).toBeVisible();
    rerender(timeline([request("2026-08-01T02:00:00")]));
    expect(screen.getByText("State unknown")).toBeVisible();
    expect(screen.getByText(/Deadline unknown/)).toBeVisible();
  });

  it("does not offer a missing request or one without the required action", () => {
    const { rerender } = render(timeline([{ ...approval, meta: { interaction: { revision: 0 } } }]));
    expect(screen.getByText("State unknown")).toBeVisible();
    rerender(timeline([{ ...waiting, meta: { interaction: { revision: 0, question, allowed_actions: ["pause"] } } }]));
    expect(screen.getByText("Closed")).toBeVisible();
  });

  it("uses registered service IDs in the selected environment and never guesses a missing service", () => {
    const child = (parent_service?: string, parent_task_id = "source-1") => timeline([{
      status: "running", meta: { interaction: { revision: 0, parent_task_id, parent_service, parent_revision: 0 } },
    }]);
    const { rerender } = render(child("intake"));
    expect(screen.getByRole("link", { name: "intake/source-1" })).toHaveAttribute("href", "/tasks/intake/source-1?environment=demo");
    expect(screen.getByText(/Parent task/)).toHaveTextContent("Revision 0");
    rerender(child("translation"));
    expect(screen.getByRole("link")).toHaveAttribute("href", "/tasks/translation/source-1?environment=demo");
    for (const service of ["other", "unregistered", undefined]) {
      rerender(child(service));
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.getByText(/source-1/)).toBeVisible();
    }
    rerender(child("intake", ".."));
    expect(screen.queryByRole("link")).toBeNull();
    rerender(child("translation", identity.task_id));
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("ignores unrelated and malformed evidence and never exposes raw action inputs", () => {
    const { rerender } = render(timeline([
      { status: "running" }, { ...waiting, task_id: "other" }, { ...waiting, service_id: "other" },
      ...[null, [], { revision: -1 }, { revision: 1.5 }, { revision: "0" }].map((interaction) => ({ meta: { interaction } })),
    ], { ...approval, task_id: "other" }));
    expect(screen.queryByRole("heading")).toBeNull();
    rerender(timeline([{
      timestamp: "2026-08-01T00:00:01Z", status: "feedback",
      meta: { interaction: {
        revision: 0, action: "change_language", disposition: "received", input: { secret: "hidden" },
        question: { choices: [{ secret: "hidden" }, "English", null] }, reason: ["hidden"],
      } },
    }], { ...approval, timestamp: "2026-08-01T00:00:00Z" }));
    const list = within(screen.getByRole("list", { name: /Interactions/ }));
    expect(list.getByText("change_language")).toBeVisible();
    expect(list.getByText("English")).toBeVisible();
    expect(list.queryByText(/hidden|received|Publish|Applied|Rejected/)).toBeNull();
    expect(list.getByRole("time")).toHaveAttribute("datetime", "2026-08-01T00:00:01Z");
  });
});
