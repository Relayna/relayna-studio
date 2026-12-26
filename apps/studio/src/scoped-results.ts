// Client-side federation keeps environment filtering within existing service APIs.
// Each cursor stores positions, never retained task payloads.
export async function scopedResults<T>(
  serviceIds: string[], cursor: string | null | undefined, limit: number,
  fetchPage: (serviceId: string, cursor: string | null) => Promise<{ items: T[]; next_cursor?: string | null }>,
  order: (item: T) => string,
) {
  type Position = { cursor: string | null; head?: string; skip?: number; done?: boolean };
  type Page = { sid: string; rows: T[]; key: string; following?: string | null };
  const positions: Record<string, Position> = Object.assign(Object.create(null), cursor ? JSON.parse(decodeURIComponent(cursor)) : {});
  const pages = new Map<string, Page>();
  const empty = new Set<string>();
  const errors: Array<{ service_id: string; detail: string }> = [];
  const scanned = new Set<string>();
  async function load(sid: string) {
    const position = positions[sid] ||= { cursor: null };
    if (position.done) return;
    try {
      const payload = await fetchPage(sid, position.cursor);
      // The page may have shifted since the last read. Resume at its first
      // unconsumed key, or the next older row if that key disappeared.
      const { head } = position;
      let start = position.skip ?? 0; // Older cursors used a numeric offset.
      if (head !== undefined) {
        start = payload.items.findIndex((row) => order(row) === head);
        if (start < 0) start = payload.items.findIndex((row) => order(row).localeCompare(head) < 0);
      }
      const rows = start < 0 ? [] : payload.items.slice(start);
      scanned.add(sid);
      if (rows.length) {
        pages.set(sid, { sid, rows, key: order(rows[0]), following: payload.next_cursor });
      } else if (payload.next_cursor && payload.next_cursor !== position.cursor) {
        positions[sid] = { cursor: payload.next_cursor, head };
        empty.add(sid);
      } else position.done = true;
    } catch (error) { errors.push({ service_id: sid, detail: error instanceof Error ? error.message : "Service read failed." }); }
  }
  // A free worker can start another service even when a previous read is slow.
  async function loadHeads(ids: string[]) {
    const pending = ids.values();
    async function worker() {
      for (const sid of pending) await load(sid);
    }
    await Promise.all(Array.from({ length: Math.min(4, ids.length) }, worker));
  }
  await loadHeads(serviceIds);

  const items: T[] = [];
  // Resolve filtered pages before choosing a competing head. Bound the work
  // even for providers that keep returning empty continuations.
  let emptyRounds = 8;
  while (items.length < limit && pages.size) {
    if (empty.size) {
      if (!emptyRounds--) break;
      const ids = [...empty];
      empty.clear();
      await loadHeads(ids);
      continue;
    }
    // Only the selected head changes on each step. Keep all other sort keys.
    let newest: Page | undefined;
    for (const page of pages.values()) {
      if (!newest || (page.key.localeCompare(newest.key) || page.sid.localeCompare(newest.sid)) > 0) newest = page;
    }
    if (!newest) break;
    const { sid, rows, following } = newest;
    items.push(rows.shift()!);
    if (rows.length) {
      newest.key = order(rows[0]);
    } else {
      pages.delete(sid);
      if (following && following !== positions[sid].cursor) {
        positions[sid] = { cursor: following };
        if (items.length < limit) await load(sid);
      } else positions[sid].done = true;
    }
  }
  for (const { sid, key } of pages.values()) positions[sid] = { cursor: positions[sid].cursor, head: key };
  const failed = new Set(errors.map((error) => error.service_id));
  const more = serviceIds.some((sid) => {
    const position = positions[sid];
    return !position.done && (!failed.has(sid) || position.cursor || position.head !== undefined);
  });
  return { count: items.length, items, next_cursor: more ? encodeURIComponent(JSON.stringify(positions)) : null, errors, scanned_services: [...scanned] };
}
