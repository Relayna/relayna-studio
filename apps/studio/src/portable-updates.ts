import { useEffect, useRef, useState } from "react";
import { requestJson, StudioApiError } from "./api";
import { normalizeStatusValue, TASK_TERMINAL_STATUSES } from "./task-history";
import type { StudioTaskDetail } from "./types";

const deniedMessage = "Live access denied. Reload to check authorized history.";
const accessDenied = (detail: StudioTaskDetail) => detail.errors.some(error => error.code === "upstream_auth_failure");

export function usePortableUpdates(detail: StudioTaskDetail | null, update: (next: StudioTaskDetail | null) => void) {
  const [message, setMessage] = useState("");
  const deniedSnapshot = useRef<StudioTaskDetail | null>(null);
  useEffect(() => {
    const event = detail?.latest_status?.event;
    if (!detail || TASK_TERMINAL_STATUSES.has(normalizeStatusValue(event?.status)) || accessDenied(detail)) {
      setMessage("");
      return;
    }
    if (deniedSnapshot.current === detail) {
      setMessage(deniedMessage);
      return;
    }
    const { service_id, task_id, joined_refs, join_warnings } = detail;
    const path = "/studio/tasks/" + encodeURIComponent(detail.service_id) + "/" + encodeURIComponent(detail.task_id);
    const routes = detail.service.capabilities?.supported_routes;
    const cursor = event?.event_id;
    const stream = typeof cursor === "string" && cursor && Array.isArray(routes) && routes.includes("status.events");
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: number;
    function schedule(delay: number) {
      if (!signal.aborted) timer = window.setTimeout(refresh, delay);
    }
    async function refresh() {
      if (signal.aborted || document.hidden) return;
      try {
        const next = await requestJson<StudioTaskDetail>(path + "?join=none", { signal, cache: "no-store" });
        if (signal.aborted) return;
        if (next.service_id !== service_id || next.task_id !== task_id) {
          update(null);
          return;
        }
        // A lightweight status refresh does not re-run cross-service joins.
        update(accessDenied(next) ? next : { ...next, joined_refs, join_warnings });
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof StudioApiError && [401, 403, 404].includes(error.status)) {
          update(null);
          return;
        }
        setMessage("Connection lost. Showing the last snapshot while reconnecting.");
        schedule(5000);
      }
    }
    function stopFollowing() {
      deniedSnapshot.current = detail;
      controller.abort();
      setMessage(deniedMessage);
    }
    async function watch() {
      if (signal.aborted || document.hidden) return;
      if (stream) {
        setMessage("Following live updates from the service.");
        try {
          const result = await requestJson<{ state: string }>(path + "/changes?after=" + encodeURIComponent(cursor), { signal, cache: "no-store" });
          if (signal.aborted) return;
          if (result.state === "denied") return stopFollowing();
          if (result.state !== "unavailable") {
            if (result.state === "gap") setMessage("Stream gap. Reloading retained history.");
            schedule(300);
            return;
          }
        } catch (error) {
          if (signal.aborted) return;
          if (error instanceof StudioApiError && [401, 403].includes(error.status)) return stopFollowing();
        }
      }
      setMessage("Checking status and history every 3 seconds.");
      schedule(3000);
    }
    function visible() {
      if (!document.hidden) {
        window.clearTimeout(timer);
        void refresh();
      }
    }
    document.addEventListener("visibilitychange", visible);
    void watch();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [detail, update]);
  return message;
}
