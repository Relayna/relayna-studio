import { startTransition, useEffect, useRef, useState } from "react";
import { fetchServiceEvents, fetchTaskEvents } from "./api";
import { mergeControlPlaneEvent, sortControlPlaneEvents } from "./ui";
import type { StudioControlPlaneEvent, StudioEventListResponse } from "./types";

export function useLiveEvents(serviceId: string, taskId?: string) {
  const [events, setEvents] = useState<StudioEventListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [streamState, setStreamState] = useState("Connecting to live updates…");
  // Only arrivals during the active read may outlive its snapshot. Older rows
  // can belong to a different range or have expired from retained history.
  const pending = useRef<Map<string, StudioControlPlaneEvent> | null>(null);

  useEffect(() => {
    setEvents(null);
    setLoading(false);
    setError(null);
    setStreamState("Connecting to live updates…");
    if (!serviceId || typeof EventSource === "undefined") return;
    const path = taskId
      ? `tasks/${encodeURIComponent(serviceId)}/${encodeURIComponent(taskId)}`
      : `services/${encodeURIComponent(serviceId)}`;
    const source = new EventSource(`/studio/${path}/events/stream`);
    let active = true;
    source.addEventListener("open", () => setStreamState("Live updates connected"));
    source.addEventListener("error", () => setStreamState("Live updates disconnected. Reconnecting; displayed data may be stale."));
    source.addEventListener("event", (message) => {
      if (!active) return;
      try {
        const parsed = JSON.parse((message as MessageEvent<string>).data) as StudioControlPlaneEvent;
        if (parsed.service_id !== serviceId || (taskId && parsed.task_id !== taskId)) return;
        pending.current?.set(parsed.dedupe_key, parsed);
        startTransition(() => {
          setEvents((current) => {
            const items = mergeControlPlaneEvent(current?.items || [], parsed);
            return { count: items.length, items, next_cursor: current?.next_cursor || null };
          });
        });
      } catch {
        return;
      }
    });
    return () => {
      active = false;
      source.close();
    };
  }, [serviceId, taskId]);

  useEffect(() => () => { pending.current = null; }, [serviceId, taskId]);

  async function reload(window?: { from: string; to: string }) {
    const arrivals = new Map<string, StudioControlPlaneEvent>();
    pending.current = arrivals;
    setLoading(true);
    setError(null);
    try {
      const snapshot = await (taskId ? fetchTaskEvents(serviceId, taskId) : fetchServiceEvents(serviceId, window));
      if (pending.current !== arrivals) return;
      if (arrivals.size) {
        const retained = snapshot.items.filter((item) => !arrivals.has(item.dedupe_key));
        const items = sortControlPlaneEvents([...retained, ...arrivals.values()]);
        setEvents({ ...snapshot, count: items.length, items });
      } else {
        setEvents(snapshot);
      }
    } catch (cause) {
      if (pending.current !== arrivals) return;
      setError(cause instanceof Error ? cause.message : taskId ? "Unable to load task timeline." : "Unable to load service activity.");
    } finally {
      if (pending.current === arrivals) {
        pending.current = null;
        setLoading(false);
      }
    }
  }

  return { events, loading, error, streamState, reload };
}
