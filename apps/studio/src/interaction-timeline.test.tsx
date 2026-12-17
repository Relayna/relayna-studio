import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConversationCapability } from "./conversation-capability";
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

const service: StudioTaskDetail["service"] = {
  service_id: "translation", environment: "demo", name: "Translation", base_url: "https://example.test",
  tags: [], auth_mode: "internal_network", status: "registered",
};

function timeline(events: Event[], latest?: Event, gateway_usage?: NonNullable<StudioTaskDetail["history"]>["gateway_usage"]) {
  const detail: StudioTaskDetail = {
    ...identity,
    service,
    task_ref: { ...identity, parent_refs: [], child_refs: [] },
    history: { ...identity, count: events.length, events, gateway_usage },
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

describe("conversation discovery", () => {
  it("requires the feature flag, tolerates older registries and projects only known settings", () => {
    const conversation = {
      version: "1.0", strategy: "live", output: "text", side_effects: "read_only",
      natural_language: true, streaming: true, revisions: true, secret: "hidden",
    };
    const feature_flags = ["relayna.conversation.v1"];
    const card = (capabilities: Event, compact = false) =>
      <ConversationCapability service={{ ...service, capabilities }} compact={compact} />;
    const { rerender, container } = render(card({ conversation }));
    expect(container).toBeEmptyDOMElement();
    rerender(card({ feature_flags }, true));
    expect(screen.getByText("Conversation v1")).toBeVisible();
    rerender(card({ feature_flags }));
    expect(screen.getByText(/settings unavailable/)).toBeVisible();
    rerender(card({ feature_flags, conversation: { ...conversation, strategy: "hidden" } }));
    expect(container).not.toHaveTextContent("hidden");
    rerender(card({ feature_flags, conversation }));
    expect(container).toHaveTextContent("live · text · read only · messages · streaming · revisions");
    expect(container).not.toHaveTextContent("hidden");
    rerender(card({ feature_flags, conversation: {
      ...conversation, output: "sources", side_effects: "external", natural_language: false, streaming: false, revisions: false,
    } }));
    expect(container).toHaveTextContent("sources · external side effects · structured actions only · no streaming · no revisions");
  });
});

describe("conversation history", () => {
  const published = (content_revision: number, text: string, parent_content_revision?: number) => ({
    status: "running", result: { text, secret: "hidden" },
    meta: { conversation: { content_revision, parent_content_revision } },
  });
  const frame = (revision: number, sequence: number, text: string) => ({
    status: "running", result: { text },
    meta: { interaction: { revision }, conversation: { partial: true, sequence } },
  });

  it("compares unique publications, defaults to the branch parent and handles Unicode without interpreting markup", () => {
    const first = published(1, "a😀<b>end");
    const second = published(2, "a😃<b>end", 1);
    const third = published(3, "a😀<b>end", 1);
    const { container } = render(timeline([first, second, second, third], third));
    expect(screen.getByText("Branch from content 1")).toBeVisible();
    fireEvent.click(screen.getByText("Compare content revisions (3)"));
    const from = screen.getByRole("combobox", { name: "From" });
    const to = screen.getByRole("combobox", { name: "To" });
    expect(from).toHaveValue("1");
    expect(to).toHaveValue("3");
    expect(screen.getByText("Identical text")).toBeVisible();
    fireEvent.change(from, { target: { value: "2" } });
    expect(container.querySelector("del")).toHaveTextContent("😃");
    expect(container.querySelector("ins")).toHaveTextContent("😀");
    expect(container.querySelector("b")).toBeNull();
    fireEvent.change(to, { target: { value: "2" } });
    expect(from).toHaveValue("1");
    expect(container.querySelector("ins")).toHaveTextContent("😃");
    fireEvent.change(to, { target: { value: "1" } });
    expect(from).toHaveValue("3");
    expect(container).not.toHaveTextContent("hidden");
  });

  it("keeps feedback replies distinct at a single command revision and omits unrelated messages", () => {
    const feedback = (reply_to: string, message: string) => ({
      status: "feedback", message, meta: {
        interaction: { revision: 2, action: "message", input: { text: "hidden" } },
        conversation: { reply_to, description: "Language check", arbitrary: "hidden" },
      },
    });
    const { container } = render(timeline([
      { status: "completed", message: "hidden" }, feedback("question-1", "Thai"),
      { ...feedback("foreign", "hidden"), task_id: "other" },
    ], feedback("question-2", "English")));
    expect(screen.getByText("Reply to question-2")).toBeVisible();
    expect(screen.getByText("Thai")).toBeVisible();
    expect(screen.getByText("English")).toBeVisible();
    expect(screen.getAllByText("Language check")).toHaveLength(2);
    expect(container).not.toHaveTextContent("hidden");
    expect(screen.getByText("Task tokens · unavailable")).toBeVisible();
    expect(screen.getByText(/Queued to first output · n\/a/)).toBeVisible();
  });

  it("keeps the question open for a reply at the same interaction revision", () => {
    const reply = {
      status: "feedback", message: "I need the meaning of bank.",
      meta: { interaction: { revision: 0, action: "message" }, conversation: { reply_to: "explain" } },
    };
    const { rerender } = render(timeline([waiting], reply));
    expect(screen.getByText("Active")).toBeVisible();
    rerender(timeline([waiting, reply], { status: "feedback", meta: { interaction: { revision: 1, action: "answer" } } }));
    expect(screen.getByText("Closed")).toBeVisible();
  });

  it("replaces cumulative frames by sequence, clears them on supersession and keeps measured zero", () => {
    const timestamp = "2026-01-01T00:00:00Z";
    const history = [
      { status: "queued", timestamp }, { ...frame(1, 0, "old"), timestamp },
      frame(1, 2, "current"), frame(1, 1, "old"),
    ];
    const usage = { total_tokens: 0, input_tokens: 0, output_tokens: 0, observations: 1, estimated_cost_usd: null, source_available: false };
    const { rerender, container } = render(timeline(history, frame(1, 3, "newest"), usage));
    expect(screen.getByText(/Partial output · Revision 1 · Sequence 3/)).toBeVisible();
    expect(screen.getByText("newest")).toBeVisible();
    expect(container).not.toHaveTextContent(/old|current/);
    expect(screen.getByText("Queued to first output · 0 ms")).toBeVisible();
    expect(screen.getByText("Task tokens · 0 (export unavailable)")).toBeVisible();
    rerender(timeline(history));
    expect(screen.getByText("current")).toBeVisible();
    rerender(timeline([...history, frame(2, 0, "replacement"), frame(1, 8, "old")]));
    expect(screen.getByText("replacement")).toBeVisible();
    expect(container).not.toHaveTextContent("old");
    for (const event of [{ status: "cancelled" }, { status: "revising", meta: { interaction: { revision: 2 } } }, published(1, "final")]) {
      rerender(timeline(history, event));
      expect(container).not.toHaveTextContent("Partial output");
    }
    rerender(timeline([...history, published(1, "final")], frame(1, 9, "old")));
    expect(container).not.toHaveTextContent(/Partial output|old/);
    expect(screen.getByText("Retained partial updates · 2")).toBeVisible();
    fireEvent.click(screen.getByText("View content revision 1"));
    expect(screen.getByText("final")).toBeVisible();
  });

  it("withholds gated, conflicting, malformed and credential-like content", () => {
    const hidden = published(1, "hidden");
    const { rerender, container } = render(timeline([hidden, frame(1, 1, "hidden")], approval));
    expect(screen.getByText("Publish?")).toBeVisible();
    expect(container).not.toHaveTextContent(/hidden|Partial output|Content 1/);
    rerender(timeline([approval, hidden], { ...published(2, "approved"), status: "completed" }));
    expect(container).toHaveTextContent("approved");
    expect(container).not.toHaveTextContent("hidden");
    rerender(timeline([
      hidden, published(1, "conflict"), published(1, "hidden"), published(0, "hidden"),
      published(2, "Bearer hidden"), published(3, "hidden".repeat(6000)),
      { meta: { conversation: { partial: "yes", content_revision: 4 } }, result: { text: "hidden" } },
      { meta: { conversation: { partial: true, content_revision: 5, sequence: 2 } }, result: { text: "hidden" } },
      { meta: { conversation: { reply_to: "request" } }, message: "api_key=hidden" },
      { meta: { conversation: { description: "hidden".repeat(50) } } },
      { ...published(6, "hidden"), service_id: "unrelated" },
      frame(2, 1, "password=hidden"),
    ]));
    expect(container).toHaveTextContent("Content text unavailable");
    expect(screen.getByText("Text unavailable")).toBeVisible();
    expect(container).not.toHaveTextContent(/hidden|conflict|Compare content|View content/);
  });
});
