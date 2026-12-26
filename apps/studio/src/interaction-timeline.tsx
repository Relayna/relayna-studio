import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ContentComparison } from "./content-comparison";
import { useStudioServices } from "./services-context";
import { estimatedCost, interactionHistory } from "./task-history";
import type { StudioTaskDetail } from "./types";
import { formatDuration, formatTimestamp, SectionCard, TaskRefLink } from "./ui";
import "./interaction-timeline.css";

type Interaction = NonNullable<ReturnType<typeof interactionHistory>["rows"][number]["interaction"]>;
type Versions = ReturnType<typeof interactionHistory>["versions"];

function VersionUsage({ versions }: { versions: Versions }) {
  if (!versions.length) return null;
  return (
    <section aria-label="Version usage">
      <strong>Version usage</strong>
      <div className="studio-inline-meta">Reported by the service for each published version. Gateway totals cover the whole task.</div>
      <ul className="version-usage studio-surface-scroll" tabIndex={0}>
        {versions.map(({ id, usage, text }) => {
          const { input, output, cost, latency, reused, model } = usage;
          const total = input != null && output != null && Number.isSafeInteger(input + output) ? input + output : null;
          return (
            <li key={id}>
              <strong>Content {id}</strong>
              {text === null ? <span>Conflicting publications</span> :
                Object.values(usage).every((value) => value == null) ? <span>Usage unavailable</span> : (
                  <dl>
                    <div><dt>Model</dt><dd>{model ?? "Unavailable"}</dd></div>
                    <div><dt>Input tokens</dt><dd>{input ?? "Unavailable"}</dd></div>
                    <div><dt>Output tokens</dt><dd>{output ?? "Unavailable"}</dd></div>
                    <div><dt>Total tokens</dt><dd>{total ?? "Unavailable"}</dd></div>
                    <div><dt>Est. cost (USD)</dt><dd>{estimatedCost(cost)}</dd></div>
                    <div><dt>Render time</dt><dd>{latency == null ? "Unavailable" : `${latency} ms`}</dd></div>
                    <div><dt>Reused segments</dt><dd>{reused ?? "Unavailable"}</dd></div>
                  </dl>
                )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ParentTask({ interaction, detail }: { interaction: Interaction; detail: StudioTaskDetail }) {
  const { servicesById } = useStudioServices();
  const [params] = useSearchParams();
  const environment = params.get("environment");
  const { parentService, parentId, parentRevision } = interaction;
  if (!parentId) return null;
  const service = parentService === detail.service_id ? detail.service : servicesById.get(parentService ?? "");
  const canLink = service && (!environment || service.environment === environment) &&
    !(service.service_id === detail.service_id && parentId === detail.task_id) &&
    [service.service_id, parentId].every((id) => id !== "." && id !== ".." && !id.includes("/"));
  return (
    <div className="studio-inline-meta">
      Parent task{" "}
      {canLink ? (
        <TaskRefLink taskRef={{ service_id: service.service_id, task_id: parentId }} />
      ) : (
        <span>{parentService && `${parentService}/`}{parentId}</span>
      )}
      {parentRevision !== undefined && ` · Revision ${parentRevision}`}
    </div>
  );
}

function RequestState({ current, interaction }: { current: boolean; interaction: Interaction }) {
  const question = interaction.question;
  const expiry = question?.expiry;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!current || !expiry || expiry <= now) return;
    const delay = Math.min(expiry - Date.now(), 2_147_483_647);
    const timer = window.setTimeout(() => setNow(Date.now()), delay);
    return () => window.clearTimeout(timer);
  }, [current, expiry, now]);

  if (!current) return <span className="studio-inline-meta">Closed</span>;
  if (expiry != null && expiry <= now) return <strong className="interaction-expired">Expired</strong>;
  if (!question?.id || !question.prompt || Number.isNaN(expiry)) return <span>State unknown</span>;
  return <strong className="interaction-active">Active</strong>;
}

export function InteractionTimeline({ detail }: { detail: StudioTaskDetail }) {
  const { rows, open, latestOnly, versions, snapshots, partial, partialCount, firstOutputMs, usage } = interactionHistory(detail);
  if (!rows.length && !partialCount) return null;
  const parent = partial?.interaction?.parentId ? partial.interaction : rows.find(({ interaction }) => interaction?.parentId)?.interaction;
  const conversation = partialCount > 0 || rows.some((row) => row.conversation);
  const available = new Set(snapshots.map(({ id }) => id));
  return (
    <SectionCard
      title="Interaction Timeline"
      className="interaction-timeline"
      subtitle="Respond in the originating client unless Task controls are available below. Use Reload to refresh this history."
    >
      {parent && <ParentTask interaction={parent} detail={detail} />}
      {latestOnly && <div className="studio-inline-meta">Only the latest status is available.</div>}
      {conversation && (
        <div className="interaction-heading studio-inline-meta">
          {partialCount > 0 && <span>Retained partial updates · {partialCount}</span>}
          <span>Queued to first output · {formatDuration(firstOutputMs)}</span>
          <strong>Gateway</strong>
          <span>Task tokens · {usage && usage.observations > 0 ? usage.total_tokens : "unavailable"}
            {usage && !usage.source_available && " (export unavailable)"}</span>
          <span>Task estimate (USD) · {estimatedCost(usage && usage.observations > 0 ? usage.estimated_cost_usd : null)}</span>
        </div>
      )}
      {partial && (
        <div>
          <strong>Partial output · Revision {partial.interaction?.revision} · Sequence {partial.conversation?.sequence}</strong>
          <div className="conversation-text" dir="auto">{partial.conversation?.output ?? "Text unavailable"}</div>
        </div>
      )}
      <VersionUsage versions={versions} />
      <ContentComparison key={JSON.stringify([detail.service_id, detail.task_id])} snapshots={snapshots} versions={versions} />
      {!!rows.length && <ol className="studio-surface-scroll" tabIndex={0} aria-label="Interactions, newest first">
        {rows.map(({ status, timestamp, interaction, request, conversation, conflict }, index) => {
          const { revision, question, action, disposition, reason, id } = interaction ?? {};
          const title = request === "approve" ? "Approval request" : request === "answer" ? "Question" :
            action || (conversation?.reply ? "Reply" : status || "Status unknown");
          return (
            <li key={rows.length - index} className="interaction-event">
              <div className="interaction-heading">
                <strong>{title}</strong>
                {interaction && (request || question) && (conflict ? <span>State unknown</span> :
                  <RequestState current={open === interaction} interaction={interaction} />)}
                {disposition && (
                  <strong className={`interaction-${disposition}`}>{disposition === "applied" ? "Applied" : "Rejected"}</strong>
                )}
                {revision !== undefined && <span className="studio-inline-meta">Revision {revision}</span>}
                {conversation?.content && <strong>Content {conversation.content}</strong>}
                {timestamp && <time className="studio-inline-meta" dateTime={timestamp}>{formatTimestamp(timestamp)}</time>}
              </div>
              {conversation?.parent && (
                <div className="studio-inline-meta">
                  {conversation.content && conversation.parent < conversation.content - 1 ? "Branch from" : "Parent"} content {conversation.parent}
                </div>
              )}
              {conversation?.content && !available.has(conversation.content) && (
                <div className="studio-inline-meta">Content text unavailable</div>
              )}
              {conversation?.description && <div>{conversation.description}</div>}
              {conversation?.reply && <div className="studio-inline-meta">Reply to {conversation.reply}</div>}
              {conversation?.message && <div className="conversation-text" dir="auto">{conversation.message}</div>}
              {question?.prompt && <div>{question.prompt}</div>}
              {question?.choices.length ? (
                <ul aria-label="Choices">
                  {question.choices.map((choice, i) => <li key={i}>{choice}</li>)}
                </ul>
              ) : null}
              {question && (
                <div className="studio-inline-meta">
                  {question.id && `Question ${question.id}`}
                  {question.expiry != null && (
                    <span>{question.id && " · "}{Number.isFinite(question.expiry)
                      ? `Deadline ${formatTimestamp(new Date(question.expiry).toISOString())}` : "Deadline unknown"}</span>
                  )}
                </div>
              )}
              {reason && <div>{reason}</div>}
              {id && <div className="studio-inline-meta">Interaction {id}</div>}
            </li>
          );
        })}
      </ol>}
    </SectionCard>
  );
}
