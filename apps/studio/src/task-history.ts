import type { StudioTaskDetail } from "./types";

export const TASK_TERMINAL_STATUSES = new Set([
  "cancelled",
  "canceled",
  "complete",
  "completed",
  "dead_lettered",
  "dead-lettered",
  "error",
  "errored",
  "failed",
  "timeout",
  "timed_out",
  "timed-out",
]);

export function normalizeStatusValue(value: unknown) {
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

export function parseTimestamp(value: string | null | undefined) {
  if (!value) {
    return null;
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function extractRecordTimestamp(record: Record<string, unknown> | null | undefined) {
  if (!record) {
    return null;
  }
  for (const key of ["timestamp", "event_timestamp", "created_at", "updated_at", "ingested_at"]) {
    const value = record[key];
    if (typeof value === "string" && parseTimestamp(value)) {
      return value;
    }
  }
  return null;
}

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function text(value: unknown) {
  return typeof value === "string" && value.trim() ? value : undefined;
}

function strings(value: unknown) {
  return Array.isArray(value) ? value.filter((item): item is string => !!text(item)) : undefined;
}

function nonnegativeInteger(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

const usd = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", minimumFractionDigits: 6, maximumFractionDigits: 20,
});

export function estimatedCost(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || value < 0) return "Unavailable";
  // Keep sub-microdollar estimates distinct from a reported zero.
  return value > 0 && value < 1e-20 ? "$" + String(value) : usd.format(value);
}

function readInteraction(event: Record<string, unknown>) {
  const data = record(event.meta) && event.meta.interaction;
  if (!record(data)) return null;
  const revision = nonnegativeInteger(data.revision);
  if (revision === undefined) return null;
  const question = record(data.question) ? data.question : undefined;
  const expires = question?.expires_at;
  const expiry = typeof expires === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/i.test(expires)
    ? Date.parse(expires) : NaN;

  // Only project operator-visible fields. Never render an arbitrary payload or action input.
  return {
    revision,
    id: text(data.interaction_id),
    action: text(data.action),
    disposition: data.disposition === "applied" || data.disposition === "rejected" ? data.disposition : undefined,
    reason: text(data.reason),
    parentId: text(data.parent_task_id),
    parentService: text(data.parent_service),
    parentRevision: nonnegativeInteger(data.parent_revision),
    actions: strings(data.allowed_actions),
    allowsApproval: Array.isArray(data.allowed_actions) && data.allowed_actions.length === 1 && data.allowed_actions[0] === "approve",
    question: question && {
      id: text(question.id),
      prompt: text(question.prompt),
      choices: strings(question.choices) ?? [],
      expiry: expires == null ? null : expiry,
    },
  };
}

// Keep output as inert text. Reject whole values rather than comparing a masked
// or truncated pair as if it were the published content.
export function displayText(value: unknown, limit = 32_768) {
  if (typeof value !== "string" || value.length > limit || !value.trim()) return undefined;
  if (/\b(?:bearer|basic)\s+\S+|(?:authorization|password|secret|token|api[_-]?key|signature)["']?\s*[:=]|-----BEGIN [\w ]*PRIVATE KEY-----|:\/\/[^\s/:]+:[^\s/]+@|\bsk-[\w-]{12,}/i.test(value)) return undefined;
  return value;
}

export function completedText(event: Record<string, unknown>) {
  if (event.status !== "completed" || !record(event.result)) return undefined;
  if (record(event.meta) && "conversation" in event.meta) return undefined;
  return displayText(event.result.text);
}

function readUsage(value: unknown) {
  if (!record(value)) return undefined;
  const cost = value.estimated_cost_usd;
  return {
    input: nonnegativeInteger(value.input_tokens),
    output: nonnegativeInteger(value.output_tokens),
    cost: typeof cost === "number" && Number.isFinite(cost) && cost >= 0 ? cost : undefined,
    model: displayText(value.model, 256),
    latency: nonnegativeInteger(value.latency_ms),
    reused: nonnegativeInteger(value.reused_segments),
  };
}

function readConversation(event: Record<string, unknown>, gated: boolean) {
  if (!record(event.meta)) return null;
  const data = event.meta.conversation;
  if (!record(data) || (gated && event.status !== "completed")) return null;
  if (data.partial !== undefined && typeof data.partial !== "boolean") return null;
  const partial = data.partial === true;
  const content = nonnegativeInteger(data.content_revision);
  const parent = nonnegativeInteger(data.parent_content_revision);
  const sequence = nonnegativeInteger(data.sequence);
  if (partial && (gated || sequence === undefined || data.content_revision !== undefined)) return null;
  const reply = displayText(data.reply_to, 256);
  const description = displayText(data.description, 256);
  if (!partial && !content && !reply && !description && !parent) return null;
  const published = !!content && (event.status === "running" || event.status === "revising" || event.status === "completed");
  return {
    content: content || undefined,
    parent: parent && (!content || parent < content) ? parent : data.parent_content_revision == null ? undefined : null,
    published,
    usage: published ? readUsage(event.meta.revision_usage) : undefined,
    sequence: partial ? sequence : undefined,
    reply, description,
    message: reply && !gated ? displayText(event.message) : undefined,
    output: (partial || published) && record(event.result) ? displayText(event.result.text) : undefined,
  };
}

export function hasConversationEvidence(detail: StudioTaskDetail) {
  const hasMetadata = (event: Record<string, unknown> | undefined) =>
    event?.status === "waiting_for_approval" || (record(event?.meta) && "conversation" in event.meta);
  return hasMetadata(detail.latest_status?.event) || detail.history?.events.some(hasMetadata);
}

function readStatus(event: Record<string, unknown>, gated: boolean) {
  return {
    eventId: text(event.event_id),
    status: text(event.status),
    timestamp: extractRecordTimestamp(event),
    interaction: readInteraction(event),
    conversation: readConversation(event, gated),
  };
}

type Status = ReturnType<typeof readStatus>;

function isNewSnapshot(snapshot: Status, events: Status[]) {
  const last = events[events.length - 1];
  if (!last) return true;
  if (last.status && last.status !== snapshot.status && TASK_TERMINAL_STATUSES.has(last.status)) return false;
  if (last.timestamp && snapshot.timestamp && Date.parse(snapshot.timestamp) < Date.parse(last.timestamp)) return false;
  const next = snapshot.interaction;
  const previous = last.interaction;
  if (next && previous && next.revision < previous.revision) return false;
  const conversation = snapshot.conversation;
  if (conversation && (snapshot.eventId || conversation.sequence !== last.conversation?.sequence ||
      conversation.content !== last.conversation?.content || conversation.reply !== last.conversation?.reply ||
      conversation.parent !== last.conversation?.parent ||
      JSON.stringify(conversation.usage) !== JSON.stringify(last.conversation?.usage) ||
      conversation.message !== last.conversation?.message || conversation.output !== last.conversation?.output ||
      conversation.description !== last.conversation?.description)) return true;
  if (!next && snapshot.status === last.status) return false;
  return snapshot.status !== last.status || next?.revision !== previous?.revision ||
    next?.id !== previous?.id || next?.question?.id !== previous?.question?.id;
}

// Missing fields carry no evidence. Once two copies disagree, keep that
// field unavailable even if a later replay repeats one of the values.
function reconcile<T>(previous: T | null | undefined, next: T | null | undefined) {
  if (previous === undefined) return next;
  return next === undefined || previous === next ? previous : null;
}

type Usage = NonNullable<ReturnType<typeof readUsage>>;
type Publication = {
  id: number;
  text?: string | null;
  parent?: number | null;
  usage: { [K in keyof Usage]?: Usage[K] | null };
};

function retainPublication(versions: Map<number, Publication>, id: number, conversation: NonNullable<Status["conversation"]>) {
  const previous = versions.get(id);
  const { output, parent, usage } = conversation;
  const prior = previous?.usage;
  versions.set(id, {
    id,
    text: reconcile(previous?.text, output),
    parent: reconcile(previous?.parent, parent),
    usage: {
      input: reconcile(prior?.input, usage?.input),
      output: reconcile(prior?.output, usage?.output),
      model: reconcile(prior?.model, usage?.model),
      latency: reconcile(prior?.latency, usage?.latency),
      reused: reconcile(prior?.reused, usage?.reused),
      cost: reconcile(prior?.cost, usage?.cost),
    },
  });
}

export function scopedTaskEvents(detail: StudioTaskDetail) {
  const matches = (event: Record<string, unknown>) =>
    record(event) && (event.task_id == null || event.task_id === detail.task_id) &&
    (event.service_id == null || event.service_id === detail.service_id);
  const history = detail.history && matches(detail.history) ? detail.history.events.filter(matches) : [];
  const latest = detail.latest_status;
  const current = latest && matches(latest) && matches(latest.event) ? latest.event : null;
  return { history, current, matches };
}

export function interactionHistory(detail: StudioTaskDetail) {
  const { history, current, matches } = scopedTaskEvents(detail);
  const approval = (event: Record<string, unknown>) => event.status === "waiting_for_approval" ||
    (record(event.meta) && record(event.meta.interaction) && strings(event.meta.interaction.allowed_actions)?.includes("approve"));
  const gated = history.some(approval) || !!(current && approval(current));
  const events = history.map((event) => readStatus(event, gated));
  const snapshot = current && readStatus(current, gated);

  const rows = [];
  const revisions = new Map<number, Publication>();
  // The two reads can disagree even when they share a cursor. Reconcile a
  // duplicate publication without replaying its lifecycle or feedback twice.
  const duplicate = snapshot?.eventId ? events.find((event) => event.eventId === snapshot.eventId) : undefined;
  if (snapshot && !duplicate && isNewSnapshot(snapshot, events)) events.push(snapshot);
  const copy = snapshot?.conversation;
  if (copy?.published && copy.content && duplicate?.conversation?.published && duplicate.conversation.content === copy.content) {
    retainPublication(revisions, copy.content, copy);
  }
  let open: Status["interaction"] = null;
  let partial: Status | null = null;
  let revision = -1;
  let publishedRevision = -1;
  let partialCount = 0;
  let ended = false;
  const outputs: Status[] = [];
  for (const event of events) {
    const { status, interaction, conversation } = event;
    const next = interaction?.revision;
    if (TASK_TERMINAL_STATUSES.has(normalizeStatusValue(status))) ended = true;
    if (ended || (next !== undefined && next > revision)) partial = null;
    if (next !== undefined) revision = Math.max(revision, next);
    if (conversation?.sequence !== undefined) {
      // Cumulative frames replace one another only within the same command.
      if (!ended && next === revision && revision > publishedRevision && conversation.sequence > (partial?.conversation?.sequence ?? -1)) {
        partial = event;
        partialCount++;
        if (conversation.output) outputs.push(event);
      }
      continue;
    }
    if (conversation?.published && conversation.content) {
      if (next === undefined || next === revision) {
        partial = null;
        publishedRevision = revision;
      }
      if (conversation.output) outputs.push(event);
      retainPublication(revisions, conversation.content, conversation);
    }
    // A rejection or read-only answer can leave the current question open.
    const feedback = status === "feedback" && (interaction?.disposition === "rejected" || conversation?.reply);
    if (!feedback || open?.revision !== next) open = null;
    if (!interaction && !conversation) continue;
    const request = status === "waiting_for_approval" ? "approve" : status === "waiting_for_input" ? "answer" : null;
    const conflict = event === duplicate && (status !== snapshot?.status ||
      JSON.stringify(interaction) !== JSON.stringify(snapshot?.interaction));
    if (!conflict && interaction && request && (!interaction.actions || interaction.actions.includes(request))) open = interaction;
    rows.push({ ...event, request, conflict });
  }
  const start = events.find((event) => event.status === "queued")?.timestamp;
  // Later copies can invalidate an earlier publication without invalidating partials.
  const firstOutput = outputs.find(({ conversation }) =>
    conversation?.sequence !== undefined || (conversation?.content && revisions.get(conversation.content)?.text),
  )?.timestamp;
  const delay = start && firstOutput ? Date.parse(firstOutput) - Date.parse(start) : -1;
  const versions = Array.from(revisions.values()).sort((a, b) => b.id - a.id);
  const snapshots = versions.filter((item): item is Publication & { text: string } => !!item.text);
  return {
    usage: detail.history && matches(detail.history) ? detail.history.gateway_usage : null,
    rows: rows.reverse(), open: ended ? null : open, latestOnly: !history.length && !!snapshot,
    versions, snapshots, partial, partialCount, firstOutputMs: delay >= 0 ? delay : null,
  };
}
