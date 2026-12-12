// Client-side federation keeps environment filtering within existing service APIs.
// Each cursor stores positions, never retained task payloads.
export async function scopedResults<T>(
  serviceIds: string[], cursor: string | null | undefined, limit: number,
  fetchPage: (serviceId: string, cursor: string | null) => Promise<{ items: T[]; next_cursor?: string | null }>,
  order: (item: T) => string,
) {
  type Position = { cursor: string | null; skip: number; done?: boolean };
  type Page = { sid: string; rows: T[]; key: string; following?: string | null };
  const positions: Record<string, Position> = cursor ? JSON.parse(decodeURIComponent(cursor)) : {};
  const pages = new Map<string, Page>();
  const errors: Array<{ service_id: string; detail: string }> = [];
  const scanned = new Set<string>();
  async function load(sid: string) {
    const position = positions[sid] ||= { cursor: null, skip: 0 };
    if (position.done) return;
    try {
      const payload = await fetchPage(sid, position.cursor);
      const rows = payload.items.slice(position.skip);
      scanned.add(sid);
      if (rows.length) {
        pages.set(sid, { sid, rows, key: order(rows[0]), following: payload.next_cursor });
      } else if (payload.next_cursor && payload.next_cursor !== position.cursor) {
        positions[sid] = { cursor: payload.next_cursor, skip: 0 };
      } else position.done = true;
    } catch (error) { errors.push({ service_id: sid, detail: error instanceof Error ? error.message : "Service read failed." }); }
  }
  // A free worker can start another service even when a previous read is slow.
  const pending = serviceIds.values();
  async function worker() {
    for (const sid of pending) await load(sid);
  }
  await Promise.all(Array.from({ length: Math.min(4, serviceIds.length) }, worker));

  const items: T[] = [];
  while (items.length < limit) {
    // Only the selected head changes on each step. Keep all other sort keys.
    let newest: Page | undefined;
    for (const page of pages.values()) {
      if (!newest || (page.key.localeCompare(newest.key) || page.sid.localeCompare(newest.sid)) > 0) newest = page;
    }
    if (!newest) break;
    const { sid, rows, following } = newest;
    items.push(rows.shift()!);
    positions[sid].skip++;
    if (rows.length) {
      newest.key = order(rows[0]);
    } else {
      pages.delete(sid);
      if (following && following !== positions[sid].cursor) {
        positions[sid] = { cursor: following, skip: 0 };
        if (items.length < limit) await load(sid);
      } else positions[sid].done = true;
    }
  }
  const failed = new Set(errors.map((error) => error.service_id));
  const more = serviceIds.some((sid) => !positions[sid]?.done && !failed.has(sid));
  return { count: items.length, items, next_cursor: more ? encodeURIComponent(JSON.stringify(positions)) : null, errors, scanned_services: [...scanned] };
}
