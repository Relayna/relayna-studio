import { displayText, scopedTaskEvents, TASK_TERMINAL_STATUSES } from "./task-history";
import type { StudioTaskDetail } from "./types";
import { NoticeBanner, SectionCard } from "./ui";

const phases = new Map([
  ["requesting", "Requesting"], ["submitting", "Submitting job"], ["reconciling", "Reconciling submission"],
  ["polling", "Polling job"], ["waiting", "Waiting for job"], ["streaming", "Streaming"], ["dispatching", "Dispatching"],
]);

const guidance = new Map<string, string>([
  ["outcome_unknown", "Do not repeat this operation. Check the upstream record and reconcile the original request with the worker owner."],
  ["approval_denied", "The reviewer declined this operation. Check the decision in the interaction timeline."],
  ["unauthorized", "Check the worker’s authorization policy with the service owner."],
  ["expired", "The approval window closed. Verify the outcome in the originating client."],
  ["invalid_input", "Check the input against the registered service schema."],
  ["worker_unavailable", "Check that the worker has opened the Bridge adapter."],
  ["timeout", "Check the worker deadline and upstream latency."],
  ["poll_limit", "Check the remote job and the worker’s poll limit."],
  ["upstream_rejected", "Check the upstream access policy and request format."],
  ["upstream_unavailable", "Check upstream availability and the worker’s connection."],
  ["response_too_large", "Check the configured response size limit."],
  ["invalid_response", "Check the upstream media type and result mapping."],
  ["feedback_gap", "Check the retained feedback and worker checkpoints before taking action."],
  ...["stream_gap", "stream_interrupted", "event_limit"].map(code =>
    [code, "Check feed continuity and the worker’s resume settings. Partial text is incomplete."] as const),
  ...["checkpoint_missing", "checkpoint_mismatch", "checkpoint_conflict", "checkpoint_unavailable"].map(code =>
    [code, "Check the worker checkpoint store and deployment version before taking action."] as const),
  ...["tool_not_found", "ambiguous_tool", "discovery_limit", "unsafe_tool", "schema_mismatch",
    "unsupported_result", "tool_error", "protocol_error"].map(code =>
    [code, "Check the configured MCP tool, schema and server compatibility."] as const),
]);

function fields(value: unknown) {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

export function bridgeProgress(detail: StudioTaskDetail) {
  const { history, current } = scopedTaskEvents(detail);
  const events = current ? [...history, current] : history;
  // History and the status snapshot are independent reads. Only a strictly
  // newer terminal timestamp establishes a boundary for a reused task ID.
  const terminal = events.filter(event => TASK_TERMINAL_STATUSES.has(String(event.status)));
  const time = (event: Record<string, unknown>) =>
    typeof event.timestamp === "string" ? Date.parse(event.timestamp) : NaN;
  const times = terminal.map(time).filter(Number.isFinite);
  const latest = Math.max(...times);
  const previous = Math.max(...times.filter(value => value < latest));
  const deltas = new Map<number, string>();
  const steps: string[] = [];
  const seen = new Set<string>();
  let observedBridge = false;
  let failure: string | undefined;
  let final: string | undefined;
  let progress: number | undefined;
  let gap = detail.errors.some(error => error.code === "history_cursor_gap");
  let gated = false;
  let size = 0;
  for (const event of events) {
    const meta = fields(event.meta);
    gated ||= event.status === "waiting_for_approval" || !!meta?.interaction || !!meta?.conversation;
    const bridge = fields(meta?.bridge);
    if (event.status === "failed" && bridge) observedBridge = true;
    if (time(event) <= previous) continue;
    if (event.status === "completed" && (!times.length || time(event) === latest)) {
      final = displayText(fields(event.result)?.text, 131072);
    }
    if (!bridge) continue;
    if (event.status === "failed") {
      const code = typeof bridge.code === "string" ? bridge.code : "";
      failure = guidance.has(code) ? code : "unknown";
      continue;
    }
    const phase = typeof bridge.phase === "string" && phases.get(bridge.phase);
    if (!phase || event.status !== "running") continue;
    const { sequence, delta } = bridge;
    if (bridge.phase === "streaming") {
      if (typeof sequence !== "number" || !Number.isInteger(sequence) || sequence < 1 || sequence > 1024 ||
          typeof delta !== "string" || !delta || delta.length > 131072 ||
          (deltas.has(sequence) && deltas.get(sequence) !== delta)) gap = true;
      else if (!deltas.has(sequence)) {
        size += delta.length;
        if (size <= 131072) deltas.set(sequence, delta);
        else gap = true;
      }
    }
    if (typeof event.event_id === "string") {
      if (seen.has(event.event_id)) continue;
      seen.add(event.event_id);
    }
    if (steps[steps.length - 1] !== phase) steps.push(phase);
    if (bridge.phase === "waiting") {
      const value = bridge.progress;
      progress = typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 100 ? value : undefined;
    }
  }
  if (!steps.length && !failure && !(observedBridge && final)) return null;
  const ordered = Array.from(deltas.entries()).sort(([a], [b]) => a - b);
  gap ||= ordered.some(([sequence], index) => sequence !== index + 1);
  // Check the assembled value as credentials may span multiple frames.
  const partial = !gap && !gated && !terminal.length ? displayText(ordered.map(([, delta]) => delta).join(""), 131072) : undefined;
  return { steps, progress, failure, gap, count: terminal.length ? 0 : deltas.size, partial, final: failure ? undefined : final };
}

export function BridgeProgress({ progress }: { progress: NonNullable<ReturnType<typeof bridgeProgress>> }) {
  const { steps, failure, gap, count, partial, final } = progress;
  return (
    <SectionCard title="Bridge activity" className="interaction-timeline">
      {!!steps.length && <div className="studio-inline-meta">{steps.slice(-6).join(" → ")}</div>}
      {progress.progress !== undefined && <div className="interaction-heading">
        <progress aria-label="Reported job progress" max={100} value={progress.progress} />
        <strong>{progress.progress}% last reported</strong>
      </div>}
      {failure && <NoticeBanner tone="error">
        <strong>{failure}</strong> · {guidance.get(failure) ?? "Check the worker logs with the service owner."}
      </NoticeBanner>}
      {gap && <NoticeBanner tone="error">Incomplete replay. Reload Timeline to check retained events. Partial text withheld.</NoticeBanner>}
      {final ? <div><strong>Final result</strong><div className="conversation-text" dir="auto">{final}</div></div> :
        !gap && count > 0 && <div><strong>Partial output · {count} {count === 1 ? "delta" : "deltas"}</strong>
          <div className="conversation-text" dir="auto">{partial ?? "Text unavailable"}</div>
        </div>}
    </SectionCard>
  );
}
