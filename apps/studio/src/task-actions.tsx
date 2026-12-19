import { useEffect, useState } from "react";
import { requestJson, StudioApiError } from "./api";
import { useStudioAuth } from "./auth-context";
import { interactionHistory } from "./task-history";
import type { StudioTaskDetail } from "./types";
import { ConfirmationDialog, NoticeBanner, SectionCard, secondaryButtonStyle } from "./ui";

const labels = { approve: "Approve", deny: "Deny", cancel: "Request cancellation" };
type Action = keyof typeof labels;
type Options = { attempted?: boolean; actions?: Action[]; event_id?: string; question_id?: string; revision?: number };

export function TaskActions({ detail }: { detail: StudioTaskDetail }) {
  const { isAdmin } = useStudioAuth();
  const { service_id, task_id, latest_status, history } = detail;
  const event = latest_status?.event;
  const cursor = event?.event_id;
  const last = history?.events[history.events.length - 1];
  if (!isAdmin || typeof cursor !== "string" || !cursor || detail.errors.length ||
      last?.event_id !== cursor || !["running", "queued", "waiting_for_approval", "waiting_for_input"].includes(String(event?.status))) return null;
  // Discard the confirmation and any pending preview when the task advances.
  return <Decision key={JSON.stringify([service_id, task_id, cursor])} detail={detail} cursor={cursor} />;
}

function Decision({ detail, cursor }: { detail: StudioTaskDetail; cursor: string }) {
  const { task_id, service_id, service } = detail;
  const path = "/studio/tasks/" + encodeURIComponent(service_id) + "/" + encodeURIComponent(task_id) + "/actions";
  const [options, setOptions] = useState<Options>({});
  const [choice, choose] = useState<Action | null>(null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    requestJson<Options>(path, { cache: "no-store", signal: controller.signal }).then(result => {
      if (result.attempted) setNotice("A command was already attempted. Check history and the audit log before taking further action.");
      else if (result.event_id === cursor) setOptions(result);
    }).catch(() => {
      if (!controller.signal.aborted) setNotice("Task controls unavailable. Reload to check access and current state.");
    });
    return () => controller.abort();
  }, [path, cursor]);

  const open = interactionHistory(detail).open;
  const question = open?.question;
  const expiry = question?.expiry;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!expiry || expiry <= now) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(expiry - Date.now(), 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [expiry, now]);
  const review = question && question.id === options.question_id && open?.revision === options.revision &&
    question.prompt && expiry && expiry > now;
  const actions = (Object.keys(labels) as Action[]).filter(action => options.actions?.includes(action) && (action === "cancel" || review));
  if (notice) return <NoticeBanner>{notice}</NoticeBanner>;
  if (!actions.length) return null;

  async function send(action: Action) {
    setPending(true);
    try {
      await requestJson(path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, confirm_task_id: task_id, event_id: cursor, question_id: options.question_id, revision: options.revision }),
      });
      setNotice("Command received. Check the next worker status for the outcome.");
    } catch (error) {
      setNotice(error instanceof StudioApiError && [403, 409].includes(error.status) ? error.message :
        "Outcome unknown. Do not repeat this command. Check history and the audit log.");
    }
  }

  return (
    <SectionCard title="Task controls" subtitle="One Studio command per task. The worker reports the outcome.">
      <div className="interaction-heading">
        {actions.map(action => <button type="button" key={action} style={secondaryButtonStyle}
          onClick={() => choose(action)}>{labels[action]}</button>)}
      </div>
      {choice && actions.includes(choice) && <ConfirmationDialog
        title={labels[choice] + " · " + service_id}
        body={<div className="interaction-timeline">
          <p>{service.environment} · {task_id}</p>
          {choice === "cancel" ? <p>Request graceful cancellation. The upstream operation may still complete.</p> :
            <><p>{question?.prompt}</p><p>Revision {options.revision} · {choice === "approve" ?
              "Approval can authorize an external write." : "Denial can stop this operation."}</p></>}
        </div>}
        confirmLabel={"Confirm · " + labels[choice]} cancelLabel="Go back" pending={pending}
        challengeLabel="Type the task ID to confirm" challengeText={task_id} tone="danger"
        onCancel={() => choose(null)} onConfirm={() => void send(choice)}
      />}
    </SectionCard>
  );
}
