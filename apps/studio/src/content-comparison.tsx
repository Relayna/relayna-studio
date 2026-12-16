import { useState } from "react";

import type { interactionHistory } from "./task-history";
import { inputStyle } from "./ui";

type Snapshots = ReturnType<typeof interactionHistory>["snapshots"];

// A single changed range keeps comparison linear even for long, unrelated
// translations. Work in Unicode code points so an edit never splits a surrogate.
function changedRange(before: string, after: string) {
  const left = Array.from(before);
  const right = Array.from(after);
  const length = Math.min(left.length, right.length);
  let start = 0;
  let end = 0;
  while (start < length && left[start] === right[start]) start++;
  while (end < length - start && left[left.length - end - 1] === right[right.length - end - 1]) end++;
  return {
    prefix: left.slice(0, start).join(""),
    removed: left.slice(start, left.length - end).join(""),
    added: right.slice(start, right.length - end).join(""),
    suffix: left.slice(left.length - end).join(""),
  };
}

export function ContentComparison({ snapshots }: { snapshots: Snapshots }) {
  const [from, setFrom] = useState<number>();
  const [to, setTo] = useState<number>();
  const latest = snapshots[0];
  if (!latest) return null;
  if (snapshots.length === 1) return (
    <details>
      <summary>View content revision {latest.id}</summary>
      <div className="conversation-text" dir="auto">{latest.text}</div>
    </details>
  );

  const after = snapshots.find((item) => item.id === to) ?? latest;
  const before = snapshots.find((item) => item.id === (from ?? after.parent) && item !== after) ??
    snapshots.find((item) => item !== after)!;
  const { prefix, removed, added, suffix } = changedRange(before.text, after.text);
  return (
    <details>
      <summary>Compare content revisions ({snapshots.length})</summary>
      <div className="conversation-compare">
        <label>From
          <select style={inputStyle} value={before.id} onChange={(event) => setFrom(Number(event.target.value))}>
            {snapshots.filter((item) => item !== after).map(({ id }) => <option key={id} value={id}>Content {id}</option>)}
          </select>
        </label>
        <label>To
          <select style={inputStyle} value={after.id} onChange={(event) => {
            setTo(Number(event.target.value));
            setFrom(undefined);
          }}>
            {snapshots.map(({ id }) => <option key={id} value={id}>Content {id}</option>)}
          </select>
        </label>
      </div>
      {removed || added ? (
        <>
          <p className="studio-inline-meta">Highlighted from the first difference to the last.</p>
          <div className="conversation-compare">
            <div className="conversation-text" dir="auto">{prefix}<del>{removed}</del>{suffix}</div>
            <div className="conversation-text" dir="auto">{prefix}<ins>{added}</ins>{suffix}</div>
          </div>
        </>
      ) : <><p>Identical text</p><div className="conversation-text" dir="auto">{after.text}</div></>}
    </details>
  );
}
