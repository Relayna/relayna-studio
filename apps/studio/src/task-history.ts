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

function readStatus(event: Record<string, unknown>) {
  return {
    eventId: text(event.event_id),
    status: text(event.status),
    timestamp: extractRecordTimestamp(event),
    interaction: readInteraction(event),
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
  if (!next && snapshot.status === last.status) return false;
  if (next && previous && next.revision < previous.revision) return false;
  return snapshot.status !== last.status || next?.revision !== previous?.revision ||
    next?.id !== previous?.id || next?.question?.id !== previous?.question?.id;
}

export function interactionHistory(detail: StudioTaskDetail) {
  const matches = (event: Record<string, unknown>) =>
    record(event) && (event.task_id == null || event.task_id === detail.task_id) &&
    (event.service_id == null || event.service_id === detail.service_id);
  const history = detail.history && matches(detail.history) ? detail.history.events.filter(matches) : [];
  const events = history.map(readStatus);
  const latest = detail.latest_status;
  const snapshot = latest && matches(latest) && matches(latest.event) ? readStatus(latest.event) : null;

  // Studio reads latest status and retained history independently. Include a newer
  // snapshot once, without collapsing distinct feedback events at the same revision.
  if (snapshot && isNewSnapshot(snapshot, events)) events.push(snapshot);

  const rows = [];
  let open: Status["interaction"] = null;
  for (const { status, timestamp, interaction } of events) {
    // A rejection records feedback but leaves the current question at its revision.
    const rejected = status === "feedback" && interaction?.disposition === "rejected";
    if (!rejected || open?.revision !== interaction.revision) open = null;
    if (!interaction) continue;
    const request = status === "waiting_for_approval" ? "approve" : status === "waiting_for_input" ? "answer" : null;
    if (request && (!interaction.actions || interaction.actions.includes(request))) open = interaction;
    rows.push({ status, timestamp, interaction, request });
  }
  return { rows: rows.reverse(), open, latestOnly: !history.length && !!snapshot };
}
