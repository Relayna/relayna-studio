import { useEffect, useState } from "react";
import { requestJson, StudioApiError } from "./api";
import { useStudioAuth } from "./auth-context";
import { interactionHistory, scopedTaskEvents } from "./task-history";
import type { StudioTaskDetail } from "./types";
import { ConfirmationDialog, NoticeBanner, SectionCard, secondaryButtonStyle } from "./ui";

const labels = { approve: "Approve", deny: "Deny", cancel: "Request cancellation" };
type Action = keyof typeof labels;
type Options = { attempted?: boolean; actions?: Action[]; event_id?: string; question_id?: string; question_prompt?: string; revision?: number };
type Approval = ReturnType<typeof interactionHistory>["open"];

export function TaskActions({ detail }: { detail: StudioTaskDetail }) {
  const { isAdmin } = useStudioAuth();
  if (!isAdmin || detail.errors.length) return null;
  const { history, current } = scopedTaskEvents(detail);
  const cursor = current?.event_id;
  const last = history[history.length - 1];
  if (!current || typeof cursor !== "string" || !cursor.trim() || last?.event_id !== cursor ||
      last !== detail.history?.events[detail.history.events.length - 1] ||
      last.status !== current.status || typeof current.status !== "string" ||
      !["running", "queued", "waiting_for_approval", "waiting_for_input"].includes(current.status)) return null;
  const open = current.status === "waiting_for_approval" ? interactionHistory(detail).open : null;
  // A service can reuse a cursor. Never carry a typed challenge across a changed request.
  const key = JSON.stringify([detail.service_id, detail.task_id, cursor, current.status, open]);
  return <Decision key={key} detail={detail} cursor={cursor} open={open} />;
}

function Decision({ detail, cursor, open }: { detail: StudioTaskDetail; cursor: string; open: Approval }) {
  const { task_id, service_id, service } = detail;
  const path = "/studio/tasks/" + encodeURIComponent(service_id) + "/" + encodeURIComponent(task_id) + "/actions";
  const [options, setOptions] = useState<Options>({});
  const [choice, choose] = useState<Action | null>(null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    requestJson<Options>(path + "?include_prompt=true", { cache: "no-store", signal: controller.signal }).then(result => {
      if (result.attempted) setNotice("A command was already attempted. Check history and the audit log before taking further action.");
      else if (result.event_id === cursor) setOptions(result);
    }).catch(() => {
      if (!controller.signal.aborted) setNotice("Task controls unavailable. Reload to check access and current state.");
    });
    return () => controller.abort();
  }, [path, cursor]);

  const question = open?.question;
  const expiry = question?.expiry;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!expiry || expiry <= now) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(expiry - Date.now(), 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [expiry, now]);
  const review = open?.allowsApproval && question?.id && question.id === options.question_id && open.revision === options.revision &&
    question.prompt && (options.question_prompt === undefined || question.prompt === options.question_prompt) && expiry && expiry > now;
  const actions = (Object.keys(labels) as Action[]).filter(action => options.actions?.includes(action) && (action === "cancel" || review));
  if (notice) return <NoticeBanner>{notice}</NoticeBanner>;
  if (!actions.length) return null;

  async function send(action: Action) {
    setPending(true);
    try {
      await requestJson(path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action, confirm_task_id: task_id, event_id: cursor, question_id: options.question_id, revision: options.revision,
          question_prompt: action === "cancel" ? undefined : options.question_prompt,
        }),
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
