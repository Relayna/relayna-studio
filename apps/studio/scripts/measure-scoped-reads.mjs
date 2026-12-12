// A local scheduling probe. No Studio session or network connection is used.
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";

import "./check-node-version.mjs";
import { scopedResults } from "../src/scoped-results.ts";

function percentile(values, fraction) {
  const sorted = [...values].sort((left, right) => left - right);
  return Number(sorted[Math.ceil(sorted.length * fraction) - 1].toFixed(1));
}

async function sample(ids) {
  let active = 0;
  let peak = 0;
  let firstMatch;
  const start = performance.now();
  const page = await scopedResults(ids, null, 50, async (id) => {
    peak = Math.max(peak, ++active);
    await delay(id === ids[0] ? 100 : 10);
    active--;
    if (id !== ids.at(-1)) return { items: [] };
    firstMatch = performance.now() - start;
    return { items: ["match"] };
  }, String);
  const complete = performance.now() - start;
  assert.deepEqual(page.items, ["match"]);
  assert.deepEqual(page.errors, []);
  assert.equal(page.scanned_services.length, ids.length);
  assert.ok(peak <= 4);
  return { firstMatch, complete, peak };
}

const measurements = [];
for (const services of [1, 4, 12, 40]) {
  const ids = Array.from({ length: services }, (_, index) => "service-" + index);
  const samples = [];
  for (let run = 0; run < 20; run++) samples.push(await sample(ids));
  const matches = samples.map((sample) => sample.firstMatch);
  const pages = samples.map((sample) => sample.complete);
  measurements.push({
    services,
    samples: samples.length,
    peak: Math.max(...samples.map((sample) => sample.peak)),
    matchP50ms: percentile(matches, 0.5),
    matchP95ms: percentile(matches, 0.95),
    pageP50ms: percentile(pages, 0.5),
    pageP95ms: percentile(pages, 0.95),
  });
}
console.table(measurements);
