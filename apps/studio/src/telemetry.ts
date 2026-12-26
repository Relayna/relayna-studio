import { formatTimestamp } from "./ui";
import type { StudioMetricsResponse } from "./types";

export type TimeWindowMode = "auto" | "15m" | "1h" | "12h" | "24h" | "1w" | "1mo" | "manual";
export type TimeWindow = { from: string; to: string };

const presets = {
  "15m": { minutes: 15, label: "15 minutes", step: 30 },
  "1h": { minutes: 60, label: "1 hour", step: 60 },
  "12h": { minutes: 12 * 60, label: "12 hours", step: 300 },
  "24h": { minutes: 24 * 60, label: "24 hours", step: 600 },
  "1w": { minutes: 7 * 24 * 60, label: "1 week", step: 3600 },
  "1mo": { minutes: 30 * 24 * 60, label: "1 month", step: 3600 },
};

export function metricStepSeconds(mode: TimeWindowMode) {
  return mode === "manual" || mode === "auto" ? undefined : presets[mode].step;
}

export function localDateTimeToIso(value: string) {
  if (!value.trim()) {
    return "";
  }
  const timestamp = new Date(value).getTime();
  if (Number.isNaN(timestamp)) {
    return "";
  }
  return new Date(timestamp).toISOString();
}

export function isoToLocalDateTime(value: string) {
  if (!value.trim()) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const offsetMs = date.getTimezoneOffset() * 60 * 1000;
  return new Date(date.getTime() - offsetMs).toISOString().slice(0, 16);
}

export function resolveWindow(mode: TimeWindowMode, manualFrom: string, manualTo: string) {
  if (mode === "manual") {
    return {
      from: localDateTimeToIso(manualFrom),
      to: localDateTimeToIso(manualTo),
    };
  }
  if (mode === "auto") {
    return { from: "", to: "" };
  }

  const now = Date.now();
  const durationMs = presets[mode].minutes * 60_000;
  return {
    from: new Date(now - durationMs).toISOString(),
    to: new Date(now).toISOString(),
  };
}

export const emptyWindow: TimeWindow = { from: "", to: "" };

export function describeWindow(mode: TimeWindowMode, from: string, to: string) {
  if (mode === "auto") {
    return "Auto window: unbounded to unbounded.";
  }
  if (mode === "manual") {
    return "Manual window is active. Use the local date and time fields; empty bounds stay unbounded.";
  }
  const { label } = presets[mode];
  return `Quick window: last ${label} (${from ? new Date(from).toLocaleString() : "unbounded"} to ${
    to ? new Date(to).toLocaleString() : "unbounded"
  }).`;
}

export function isInWindow(value: string, window: TimeWindow) {
  if (!value.trim()) {
    return true;
  }
  const timestamp = new Date(value).getTime();
  if (Number.isNaN(timestamp)) {
    return true;
  }
  if (window.from) {
    const fromTimestamp = new Date(window.from).getTime();
    if (!Number.isNaN(fromTimestamp) && timestamp < fromTimestamp) {
      return false;
    }
  }
  if (window.to) {
    const toTimestamp = new Date(window.to).getTime();
    if (!Number.isNaN(toTimestamp) && timestamp > toTimestamp) {
      return false;
    }
  }
  return true;
}

export function metricLabel(value: string) {
  return value
    .split("_")
    .map((part) => part.slice(0, 1).toUpperCase() + part.slice(1))
    .join(" ");
}

export function formatMetricValue(value: number | null | undefined, unit: string) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  if (unit === "bytes") {
    if (Math.abs(value) >= 1024 * 1024 * 1024) {
      return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GiB`;
    }
    if (Math.abs(value) >= 1024 * 1024) {
      return `${(value / (1024 * 1024)).toFixed(2)} MiB`;
    }
    return `${value.toFixed(0)} B`;
  }
  if (unit === "bytes_per_second") {
    return `${(value / 1024).toFixed(2)} KiB/s`;
  }
  if (unit === "cores") {
    return `${value.toFixed(3)} cores`;
  }
  if (unit === "per_second") {
    return `${value.toFixed(3)}/s`;
  }
  if (unit === "seconds") {
    return `${value.toFixed(3)}s`;
  }
  if (unit === "unix_seconds") {
    return value > 0 ? formatTimestamp(new Date(value * 1000).toISOString()) : "n/a";
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}

export function metricLatestValue(metrics: StudioMetricsResponse | null, metric: string) {
  const matchingSeries = metrics?.series.filter((item) => item.metric === metric && item.points.length) || [];
  let unit = "";
  let total = 0;
  let hasValue = false;
  for (const series of matchingSeries) {
    const point = series.points[series.points.length - 1];
    if (point.value === null || point.value === undefined || Number.isNaN(point.value)) {
      continue;
    }
    unit ||= series.unit;
    total += point.value;
    hasValue = true;
  }
  return formatMetricValue(hasValue ? total : null, unit);
}
