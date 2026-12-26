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

  it("marks a conflicting approval as unknown without duplicating the request", () => {
    const event = { ...approval, event_id: "review" };
    const latest = structuredClone(event);
    latest.meta.interaction.question.prompt = "Delete?";
    render(timeline([event], latest));
    expect(screen.getAllByText("Approval request")).toHaveLength(1);
    expect(screen.getByText("State unknown")).toBeVisible();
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

describe("portable service discovery", () => {
  it.each(["rabbitmq_redis", "spooltail"])("requires consistent flags and metadata for %s", (backend) => {
    const provider = backend === "spooltail" ? "Spooltail" : "RabbitMQ + Redis";
    const profile = { version: "1.0", mode: "standard", backend, cancellation: false, side_effects: "external", output: "sources" };
    const card = (service_profile: Event, feature_flags: string[], compact = false) =>
      <ConversationCapability service={{ ...service, capabilities: { topology_kind: backend, feature_flags, service_profile } }} compact={compact} />;
    const flags = ["relayna.service.v1"];
    const { container, rerender } = render(card(profile, []));
    expect(container).toBeEmptyDOMElement();
    rerender(card({ ...profile, backend: "invalid" }, flags));
    expect(container).toBeEmptyDOMElement();
    rerender(card(profile, [...flags, "relayna.cancel.v1"]));
    expect(container).toBeEmptyDOMElement();
    rerender(card(profile, flags, true));
    expect(screen.getByText("Standard · " + provider)).toBeVisible();
    rerender(card(profile, flags));
    expect(screen.getByText(/Sources · External side effects/)).toBeVisible();
    expect(screen.queryByText(/cancellation/)).toBeNull();
    const interactive = { ...profile, mode: "interactive", output: "text", side_effects: "read_only", cancellation: true };
    flags.push("relayna.interactions.v1", "relayna.cancel.v1");
    rerender(card(interactive, flags));
    expect(screen.getByText("Interactive · " + provider)).toBeVisible();
    expect(screen.getByText(/Text · Read only · Graceful cancellation/)).toBeVisible();
    expect(screen.queryByText(/Conversation v1/)).toBeNull();
    rerender(card({ ...interactive, mode: "conversational" }, [...flags, "relayna.conversation.v1"]));
    expect(screen.getByText("Conversational · " + provider)).toBeVisible();
    expect(screen.getByText("Conversation v1 advertised")).toBeVisible();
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
  const measured = (id: number, revision_usage: unknown, parent?: number) => {
    const event = published(id, `Text ${id}`, parent);
    return { ...event, meta: { ...event.meta, revision_usage } };
  };
  const usageRows = () => within(screen.getByRole("region", { name: "Version usage" })).getAllByRole("listitem");

  it("meters each publication once across replays, completion and latest without allocating Gateway usage", () => {
    const first = measured(1, { latency_ms: 0, input_tokens: 0, output_tokens: 0, estimated_cost_usd: 0, reused_segments: 0 });
    const second = { ...measured(2, {
      input_tokens: 6, output_tokens: 7, estimated_cost_usd: 0.00000015, model: "translation-small",
      latency_ms: 12345, reused_segments: 2, arbitrary: "hidden",
    }, 1), status: "revising" };
    const final = { ...second, status: "completed" };
    const gateway = { observations: 2, source_available: false, total_tokens: 99, input_tokens: 88, output_tokens: 11, estimated_cost_usd: 0.02 };
    const { container } = render(timeline([first, first, second, final], final, gateway));
    const rows = usageRows();
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Content 2Modeltranslation-smallInput tokens6Output tokens7Total tokens13");
    expect(rows[0]).toHaveTextContent("Est. cost (USD)$0.00000015Render time12345 msReused segments2");
    expect(rows[1]).toHaveTextContent("Content 1ModelUnavailableInput tokens0Output tokens0Total tokens0");
    expect(rows[1]).toHaveTextContent("$0.000000Render time0 msReused segments0");
    expect(screen.getByText("Task tokens · 99 (export unavailable)")).toBeVisible();
    expect(screen.getByText("Task estimate (USD) · $0.020000")).toBeVisible();
    expect(container).not.toHaveTextContent("hidden");
  });

  it("keeps missing or invalid fields unknown and rejects unrelated, gated or non-public usage", () => {
    const hidden = measured(1, { model: "hidden", latency_ms: 13 });
    const partial = frame(0, 1, "partial");
    const { container, rerender } = render(timeline([
      { ...hidden, task_id: "foreign" }, { ...hidden, service_id: "foreign" },
      { ...partial, meta: { ...partial.meta, revision_usage: hidden.meta.revision_usage } },
      { ...hidden, status: "feedback" }, { ...hidden, status: "failed" },
      { meta: { revision_usage: hidden.meta.revision_usage } },
    ]));
    expect(container).not.toHaveTextContent(/hidden|Version usage/);
    rerender(timeline([hidden, approval]));
    expect(container).not.toHaveTextContent(/hidden|Version usage/);
    rerender(timeline([hidden, approval], { ...measured(2, { latency_ms: 121 }), status: "completed" }));
    expect(usageRows()).toHaveLength(1);
    expect(usageRows()[0]).toHaveTextContent("Render time121 ms");
    expect(container).not.toHaveTextContent("hidden");
    rerender(timeline([
      published(1, "legacy"), measured(2, []), measured(3, {
        input_tokens: 10, output_tokens: "0", model: "Bearer hidden", estimated_cost_usd: -1, latency_ms: 1.1, reused_segments: -2,
      }), measured(4, { input_tokens: Number.MAX_SAFE_INTEGER, output_tokens: 1, estimated_cost_usd: Infinity, model: 9 }),
    ], undefined, { observations: 0, source_available: true, total_tokens: 0, input_tokens: 0, output_tokens: 0, estimated_cost_usd: 0 }));
    const rows = usageRows();
    expect(rows[0]).toHaveTextContent("Total tokensUnavailableEst. cost (USD)Unavailable");
    expect(rows[1]).toHaveTextContent("ModelUnavailableInput tokens10Output tokensUnavailableTotal tokensUnavailable");
    expect(rows[1]).toHaveTextContent("Est. cost (USD)UnavailableRender timeUnavailableReused segmentsUnavailable");
    expect(screen.getAllByText("Usage unavailable")).toHaveLength(2);
    expect(screen.getByText("Task tokens · unavailable")).toBeVisible();
    expect(screen.getByText("Task estimate (USD) · Unavailable")).toBeVisible();
    expect(container).not.toHaveTextContent("hidden");
  });

  it("fills missing data from latest, withholds conflicting evidence and never counts a stale snapshot", () => {
    const first = measured(1, { input_tokens: 25, model: "small" });
    const second = measured(2, { latency_ms: 35, model: "large" }, 1);
    const { rerender } = render(timeline([published(1, "Text 1")], first));
    expect(usageRows()[0]).toHaveTextContent("ModelsmallInput tokens25");
    rerender(timeline([
      first, measured(1, { input_tokens: 27, model: "small" }), first,
      second, published(2, "conflict", 1), second, { ...measured(3, null), timestamp: "2026-01-02" },
    ], { ...measured(4, { model: "stale" }), timestamp: "2026-01-01" }));
    const rows = usageRows();
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("Usage unavailable");
    expect(rows[1]).toHaveTextContent("Conflicting publications");
    expect(rows[2]).toHaveTextContent("ModelsmallInput tokensUnavailable");
    expect(screen.queryByText("large")).toBeNull();
    expect(screen.queryByText("stale")).toBeNull();
  });

  it("reconciles the latest copy of a retained publication without adding a second row", () => {
    const retained = { ...measured(1, { input_tokens: 0, model: "small" }), status: "completed", event_id: "done" };
    const latest = { ...measured(1, { input_tokens: 8, output_tokens: 0 }), status: "completed", event_id: "done" };
    const { rerender, container } = render(timeline([retained], latest));
    expect(screen.getByRole("list", { name: /Interactions/ }).children).toHaveLength(1);
    expect(usageRows()[0]).toHaveTextContent("ModelsmallInput tokensUnavailableOutput tokens0");
    fireEvent.click(screen.getByText("View content revision 1"));
    expect(screen.getByText("Text 1")).toBeVisible();
    rerender(timeline([retained], { ...latest, result: { text: "different" } }));
    expect(usageRows()[0]).toHaveTextContent("Conflicting publications");
    expect(container).not.toHaveTextContent(/Text 1|different|small|Input tokens|View content/);
    rerender(timeline([retained], { ...latest, task_id: "foreign", result: { text: "different" } }));
    expect(usageRows()[0]).toHaveTextContent("ModelsmallInput tokens0");
  });

  it("compares across branches in either order and marks missing, invalid and conflicting ancestors", () => {
    const history = [published(1, "root"), published(2, "left", 1), published(3, "right", 1),
      published(4, "deep", 2), published(6, "gap", 5), published(7, "bad", 7),
      published(8, "ambiguous", 2), published(8, "ambiguous", 3)];
    const { container, rerender } = render(timeline(history));
    fireEvent.click(screen.getByText("Compare content revisions (7)"));
    const from = screen.getByRole("combobox", { name: "From" });
    const to = screen.getByRole("combobox", { name: "To" });
    expect(screen.getByText("Lineage · Parent unknown → 8")).toBeVisible();
    expect(screen.getByText("Lineage · Parent unknown → 7")).toBeVisible();
    fireEvent.change(from, { target: { value: "4" } });
    fireEvent.change(to, { target: { value: "3" } });
    expect(from).toHaveValue("4");
    expect(screen.getByText("Lineage · 1 → 2 → 4")).toBeVisible();
    expect(screen.getByText("Lineage · 1 → 3")).toBeVisible();
    expect(container.querySelector("del")).toHaveTextContent("deep");
    expect(container.querySelector("ins")).toHaveTextContent("right");
    fireEvent.change(to, { target: { value: "6" } });
    expect(screen.getByText("Lineage · 5 (unavailable) → 6")).toBeVisible();
    rerender(timeline([published(2, "only", 1)]));
    expect(screen.getByText("Lineage · 1 (unavailable) → 2")).toBeInTheDocument();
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

  it("reuses unchanged text across refreshes but updates labels and either side of a revision", () => {
    const segment = vi.spyOn(Intl.Segmenter.prototype, "segment");
    try {
      const { container, rerender } = render(timeline([published(1, "early"), published(2, "late", 1)]));
      expect(segment).toHaveBeenCalledWith("early");
      segment.mockClear();
      rerender(timeline([published(2, "early"), published(3, "late", 2)]));
      expect(segment).not.toHaveBeenCalled();
      fireEvent.click(screen.getByText("Compare content revisions (2)"));
      expect(Array.from(container.querySelectorAll("details strong"), (node) => node.textContent))
        .toEqual(["Content 2", "Content 3"]);
      rerender(timeline([published(2, "first"), published(3, "late", 2)]));
      expect(container.querySelector("del")).toHaveTextContent("first");
      rerender(timeline([published(2, "first"), published(3, "last", 2)]));
      expect(container.querySelector("ins")).toHaveTextContent("last");
      expect(container).not.toHaveTextContent(/early|late/);
    } finally {
      segment.mockRestore();
    }
  });

  it("drops an open comparison when approval gates content and rebuilds it from available revisions", () => {
    const history = [published(1, "draft"), published(2, "edit", 1), published(3, "final", 2)];
    const { container, rerender } = render(timeline(history));
    fireEvent.click(screen.getByText("Compare content revisions (3)"));
    fireEvent.change(screen.getByRole("combobox", { name: "From" }), { target: { value: "1" } });
    expect(container.querySelector("del")).toHaveTextContent("draft");
    rerender(timeline(history, approval));
    expect(screen.getByText("Publish?")).toBeVisible();
    expect(container.querySelector("details")).toBeNull();
    expect(container).not.toHaveTextContent(/draft|edit|final/);
    rerender(timeline([history[2]]));
    fireEvent.click(screen.getByText("View content revision 3"));
    expect(screen.getByText("final")).toBeVisible();
    expect(container).not.toHaveTextContent(/draft|edit/);
    rerender(timeline(history));
    expect(screen.getByRole("combobox", { name: "From" })).toHaveValue("1");
    expect(container.querySelector("del")).toHaveTextContent("draft");
    expect(container.querySelector("ins")).toHaveTextContent("final");
  });

  it("marks separate word edits while preserving whitespace, punctuation and unchanged text", () => {
    const before = "Revenue increased 8% in March.\nCosts held steady. 😀";
    const after = "Revenue rose 8% in March.\nCosts were unchanged. 😀";
    const { container, rerender } = render(timeline([published(1, before), published(2, after, 1)]));
    fireEvent.click(screen.getByText("Compare content revisions (2)"));
    const texts = () => Array.from(container.querySelectorAll(".conversation-text"), (node) => node.textContent);
    expect(texts()).toEqual([before, after]);
    expect(container.querySelectorAll("del").length).toBeGreaterThan(1);
    expect(container.querySelectorAll("ins").length).toBeGreaterThan(1);
    for (const edit of container.querySelectorAll("del, ins")) expect(edit).not.toHaveTextContent("March");
    rerender(timeline([published(1, "Now"), published(2, "Now live")]));
    expect(texts()).toEqual(["Now", "Now live"]);
    expect(container.querySelector("del")).toBeNull();
    rerender(timeline([published(1, "Now live"), published(2, "Now")]));
    expect(container.querySelector("ins")).toBeNull();
    const long = ["left ".repeat(1000), "right ".repeat(1000)];
    rerender(timeline([published(1, long[0]), published(2, long[1])]));
    expect(screen.getByText(/Large edit/)).toBeVisible();
    expect(texts()).toEqual(long);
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

  it("never reopens a retained request after a terminal event", () => {
    const { rerender } = render(timeline([{ status: "completed" }, waiting]));
    expect(screen.getByText("Closed")).toBeVisible();
    rerender(timeline([{ status: " FAILED " }, approval]));
    expect(screen.getByText("Closed")).toBeVisible();
    expect(screen.queryByText("Active")).toBeNull();
  });

  it("times only publications that still have visible text after reconciliation", () => {
    const history = [
      { status: "queued", timestamp: "2026-01-01T00:00:00Z" },
      { ...published(1, "one"), timestamp: "2026-01-01T00:00:01Z" },
      published(1, "conflict"),
    ];
    const { rerender } = render(timeline(history));
    expect(screen.getByText("Queued to first output · n/a")).toBeVisible();
    rerender(timeline([...history, { ...published(2, "two"), timestamp: "2026-01-01T00:00:00.500Z" }]));
    expect(screen.getByText("Queued to first output · 500 ms")).toBeVisible();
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
