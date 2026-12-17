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

function readRevision(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

function readInteraction(event: Record<string, unknown>) {
  const data = record(event.meta) && event.meta.interaction;
  if (!record(data)) return null;
  const revision = readRevision(data.revision);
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
    parentRevision: readRevision(data.parent_revision),
    actions: strings(data.allowed_actions),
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
function displayText(value: unknown, limit = 32_768) {
  if (typeof value !== "string" || value.length > limit || !value.trim()) return undefined;
  if (/\b(?:bearer|basic)\s+\S+|(?:authorization|password|secret|token|api[_-]?key|signature)["']?\s*[:=]|-----BEGIN [\w ]*PRIVATE KEY-----|:\/\/[^\s/:]+:[^\s/]+@|\bsk-[\w-]{12,}/i.test(value)) return undefined;
  return value;
}

function readConversation(event: Record<string, unknown>, gated: boolean) {
  const data = record(event.meta) && event.meta.conversation;
  if (!record(data) || (gated && event.status !== "completed")) return null;
  if (data.partial !== undefined && typeof data.partial !== "boolean") return null;
  const partial = data.partial === true;
  const content = readRevision(data.content_revision);
  const parent = readRevision(data.parent_content_revision);
  const sequence = readRevision(data.sequence);
  if (partial && (gated || sequence === undefined || data.content_revision !== undefined)) return null;
  const reply = displayText(data.reply_to, 256);
  const description = displayText(data.description, 256);
  if (!partial && !content && !reply && !description && !parent) return null;
  return {
    content: content || undefined,
    parent: parent && (!content || parent < content) ? parent : undefined,
    sequence: partial ? sequence : undefined,
    reply, description,
    message: reply && !gated ? displayText(event.message) : undefined,
    output: (partial || content) && record(event.result) ? displayText(event.result.text) : undefined,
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
  if (snapshot.eventId && events.some((item) => item.eventId === snapshot.eventId)) return false;
  if (last.timestamp && snapshot.timestamp && Date.parse(snapshot.timestamp) < Date.parse(last.timestamp)) return false;
  const next = snapshot.interaction;
  const previous = last.interaction;
  if (next && previous && next.revision < previous.revision) return false;
  const conversation = snapshot.conversation;
  if (conversation && (snapshot.eventId || conversation.sequence !== last.conversation?.sequence ||
      conversation.content !== last.conversation?.content || conversation.reply !== last.conversation?.reply ||
      conversation.message !== last.conversation?.message || conversation.output !== last.conversation?.output ||
      conversation.description !== last.conversation?.description)) return true;
  if (!next && snapshot.status === last.status) return false;
  return snapshot.status !== last.status || next?.revision !== previous?.revision ||
    next?.id !== previous?.id || next?.question?.id !== previous?.question?.id;
}

export function interactionHistory(detail: StudioTaskDetail) {
  const matches = (event: Record<string, unknown>) =>
    record(event) && (event.task_id == null || event.task_id === detail.task_id) &&
    (event.service_id == null || event.service_id === detail.service_id);
  const history = detail.history && matches(detail.history) ? detail.history.events.filter(matches) : [];
  const latest = detail.latest_status;
  const current = latest && matches(latest) && matches(latest.event) ? latest.event : null;
  const approval = (event: Record<string, unknown>) => event.status === "waiting_for_approval" ||
    (record(event.meta) && record(event.meta.interaction) && strings(event.meta.interaction.allowed_actions)?.includes("approve"));
  const gated = history.some(approval) || !!(current && approval(current));
  const events = history.map((event) => readStatus(event, gated));
  const snapshot = current && readStatus(current, gated);

  // Studio reads latest status and retained history independently. Include a newer
  // snapshot once, without collapsing distinct feedback events at the same revision.
  if (snapshot && isNewSnapshot(snapshot, events)) events.push(snapshot);

  const rows = [];
  const revisions = new Map<number, { text: string; parent?: number } | null>();
  let open: Status["interaction"] = null;
  let partial: Status | null = null;
  let revision = -1;
  let publishedRevision = -1;
  let partialCount = 0;
  let ended = false;
  let firstOutput: string | null | undefined;
  for (const event of events) {
    const { status, interaction, conversation } = event;
    const next = interaction?.revision;
    if (status && TASK_TERMINAL_STATUSES.has(status)) ended = true;
    if (ended || (next !== undefined && next > revision)) partial = null;
    if (next !== undefined) revision = Math.max(revision, next);
    if (conversation?.sequence !== undefined) {
      // Cumulative frames replace one another only within the same command.
      if (!ended && next === revision && revision > publishedRevision && conversation.sequence > (partial?.conversation?.sequence ?? -1)) {
        partial = event;
        partialCount++;
        if (conversation.output && firstOutput === undefined) firstOutput = event.timestamp;
      }
      continue;
    }
    if (conversation?.content) {
      if (next === undefined || next === revision) {
        partial = null;
        publishedRevision = revision;
      }
      const { content, output, parent } = conversation;
      if (output) {
        if (firstOutput === undefined) firstOutput = event.timestamp;
        const previous = revisions.get(content);
        // A replay may repeat a publication. Conflicting copies are unsafe to compare.
        if (previous === undefined) revisions.set(content, { text: output, parent });
        else if (previous?.text !== output) revisions.set(content, null);
      }
    }
    // A rejection or read-only answer can leave the current question open.
    const feedback = status === "feedback" && (interaction?.disposition === "rejected" || conversation?.reply);
    if (!feedback || open?.revision !== next) open = null;
    if (!interaction && !conversation) continue;
    const request = status === "waiting_for_approval" ? "approve" : status === "waiting_for_input" ? "answer" : null;
    if (interaction && request && (!interaction.actions || interaction.actions.includes(request))) open = interaction;
    rows.push({ ...event, request });
  }
  const start = events.find((event) => event.status === "queued")?.timestamp;
  const delay = start && firstOutput ? Date.parse(firstOutput) - Date.parse(start) : -1;
  const snapshots = Array.from(revisions, ([id, value]) => value ? [{ id, ...value }] : []).flat().sort((a, b) => b.id - a.id);
  return {
    usage: detail.history && matches(detail.history) ? detail.history.gateway_usage : null,
    rows: rows.reverse(), open, latestOnly: !history.length && !!snapshot,
    snapshots, partial, partialCount, firstOutputMs: delay >= 0 ? delay : null,
  };
}
