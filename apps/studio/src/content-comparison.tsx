/// <reference lib="es2022.intl" />
import { useMemo, useState } from "react";

import type { interactionHistory } from "./task-history";
import { inputStyle } from "./ui";

type ComparisonProps = Pick<ReturnType<typeof interactionHistory>, "snapshots" | "versions">;
type Snapshot = ComparisonProps["snapshots"][number];

function lineage(id: number, versions: Map<number, ComparisonProps["versions"][number]>) {
  const path = [];
  // Only strictly older parent IDs survive validation. Never fill gaps by order.
  while (true) {
    const item = versions.get(id);
    if (!item || item.text === null) {
      path.push(`${id} (unavailable)`);
      break;
    }
    path.push(String(id));
    if (item.parent == null) {
      if (id !== 1 || item.parent === null) path.push("Parent unknown");
      break;
    }
    id = item.parent;
  }
  return path.reverse().join(" → ");
}

const words = typeof Intl.Segmenter === "function" ? new Intl.Segmenter(undefined, { granularity: "word" }) : null;

function tokenize(text: string) {
  return words ? Array.from(words.segment(text), (part) => part.segment) : Array.from(text);
}

function differences(before: string, after: string) {
  const left = tokenize(before);
  const right = tokenize(after);
  const length = Math.min(left.length, right.length);
  let start = 0;
  let end = 0;
  while (start < length && left[start] === right[start]) start++;
  while (end < length - start && left[left.length - end - 1] === right[right.length - end - 1]) end++;

  // Bound the longest-common-subsequence table to 1 MiB even for unrelated
  // translations. For larger edits show a single changed range with a notice.
  const a = left.slice(start, left.length - end);
  const b = right.slice(start, right.length - end);
  const stride = b.length + 1;
  const size = (a.length + 1) * stride;
  const coarse = size > 524288;
  const matches = new Uint16Array(coarse ? 0 : size);
  if (!coarse) {
    for (let i = a.length - 1; i >= 0; i--) {
      for (let j = b.length - 1; j >= 0; j--) {
        const k = i * stride + j;
        matches[k] = a[i] === b[j] ? 1 + matches[k + stride + 1] : Math.max(matches[k + stride], matches[k + 1]);
      }
    }
  }

  const prefix = left.slice(0, start).join("");
  const suffix = left.slice(left.length - end).join("");
  const removed: React.ReactNode[] = [prefix];
  const added: React.ReactNode[] = [prefix];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    const from = i;
    const to = j;
    if (coarse) {
      i = a.length;
      j = b.length;
    } else {
      while (i < a.length && j < b.length && a[i] !== b[j]) {
        const k = i * stride + j;
        if (matches[k + stride] >= matches[k + 1]) i++;
        else j++;
      }
      if (i === a.length || j === b.length) {
        i = a.length;
        j = b.length;
      }
    }
    if (i > from) removed.push(<del key={from}>{a.slice(from, i).join("")}</del>);
    if (j > to) added.push(<ins key={to}>{b.slice(to, j).join("")}</ins>);
    if (i < a.length) {
      removed.push(a[i++]);
      added.push(b[j++]);
    }
  }
  removed.push(suffix);
  added.push(suffix);
  return { removed, added, coarse };
}

function RevisionDiff({ before, after }: { before: Snapshot; after: Snapshot }) {
  const diff = useMemo(() => differences(before.text, after.text), [before.text, after.text]);
  return (
    <>
      {diff.coarse && <p className="studio-inline-meta">Large edit. Highlighted from the first difference to the last.</p>}
      <div className="conversation-compare">
        <div>
          <strong>Content {before.id}</strong>
          <div className="conversation-text" dir="auto">{diff.removed}</div>
        </div>
        <div>
          <strong>Content {after.id}</strong>
          <div className="conversation-text" dir="auto">{diff.added}</div>
        </div>
      </div>
    </>
  );
}

export function ContentComparison({ snapshots, versions }: ComparisonProps) {
  const [from, setFrom] = useState<number>();
  const [to, setTo] = useState<number>();
  const latest = snapshots[0];
  if (!latest) return null;
  const byId = new Map(versions.map((version) => [version.id, version]));
  if (snapshots.length === 1) return (
    <details>
      <summary>View content revision {latest.id}</summary>
      <div className="studio-inline-meta">Lineage · {lineage(latest.id, byId)}</div>
      <div className="conversation-text" dir="auto">{latest.text}</div>
    </details>
  );

  const after = snapshots.find((item) => item.id === to) ?? latest;
  const before = snapshots.find((item) => item.id === (from ?? after.parent) && item !== after) ??
    snapshots.find((item) => item !== after)!;
  return (
    <details>
      <summary>Compare content revisions ({snapshots.length})</summary>
      <div className="conversation-compare">
        <div>
          <label>From
            <select style={inputStyle} value={before.id} onChange={(event) => setFrom(Number(event.target.value))}>
              {snapshots.filter((item) => item !== after).map(({ id }) => <option key={id} value={id}>Content {id}</option>)}
            </select>
          </label>
          <div className="studio-inline-meta">Lineage · {lineage(before.id, byId)}</div>
        </div>
        <div>
          <label>To
            <select style={inputStyle} value={after.id} onChange={(event) => {
              const id = Number(event.target.value);
              setTo(id);
              if (id === from) setFrom(undefined);
            }}>
              {snapshots.map(({ id }) => <option key={id} value={id}>Content {id}</option>)}
            </select>
          </label>
          <div className="studio-inline-meta">Lineage · {lineage(after.id, byId)}</div>
        </div>
      </div>
      {before.text === after.text ? (
        <><p>Identical text</p><div className="conversation-text" dir="auto">{after.text}</div></>
      ) : <RevisionDiff before={before} after={after} />}
    </details>
  );
}
