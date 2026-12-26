import type { FormEvent } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { Link } from "../scoped-link";

import { scopedResults } from "../scoped-results";
import { useStudioServices } from "../services-context";
import { searchTasks } from "../api";
import {
  NoticeBanner,
  SectionCard,
  StudioIcon,
  inputStyle,
  mutedTextStyle,
  primaryButtonStyle,
  secondaryButtonStyle,
} from "../ui";
import type { StudioTaskSearchQuery, StudioTaskSearchResponse } from "../types";

// Keep the absolute instant in query state until the operator edits a field.
// Reconstructing it from the local display loses the second hour of a DST fold.
function localField(value?: string) {
  if (!value || !/(Z|[+-]\d{2}:\d{2})$/i.test(value)) return value || "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, -1);
}

function utcInstant(value: string) {
  // Older bookmarks and saved searches used offset-free datetime-local values.
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?)(Z|[+-]\d{2}:\d{2})?$/i.exec(value);
  const date = new Date(value);
  if (!match || !Number.isFinite(date.getTime())) return null;
  const instant = date.toISOString();
  const wallTime = match[1];
  // Date silently normalizes invalid dates and skipped hours at DST transitions.
  const normalized = match[2] ? new Date(wallTime + "Z").toISOString() : localField(instant);
  return normalized.startsWith(wallTime) ? instant : null;
}

function buildInitialQuery(searchParams: URLSearchParams): StudioTaskSearchQuery {
  return {
    service_id: searchParams.get("service_id") || "",
    task_id: searchParams.get("task_id") || "",
    correlation_id: searchParams.get("correlation_id") || "",
    status: searchParams.get("status") || "",
    stage: searchParams.get("stage") || "",
    from: searchParams.get("from") || "",
    to: searchParams.get("to") || "",
    limit: 50,
    cursor: null,
  };
}

export function TaskSearchPage() {
  const { state } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState<StudioTaskSearchQuery>(() => buildInitialQuery(searchParams));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestVersion = useRef(0);
  const [savedSearches, setSavedSearches] = useState<string[]>(() => { try { const saved: unknown = JSON.parse(localStorage.getItem("studio:saved-searches") || "[]"); return Array.isArray(saved) ? saved.filter((item): item is string => typeof item === "string").slice(-10) : []; } catch { return []; } });
  const services = useStudioServices();
  const environment = searchParams.get("environment") || "";
  const [result, setResult] = useState<StudioTaskSearchResponse | null>(null);

  const backServiceId = useMemo(() => searchParams.get("service_id") || query.service_id || "", [query.service_id, searchParams]);

  function normalizeWindow(params: URLSearchParams) {
    const from = params.get("from");
    const to = params.get("to");
    const start = from && utcInstant(from);
    const end = to && utcInstant(to);
    const invalid = (from && !start) || (to && !end);
    if (invalid || (start && end && start > end)) {
      requestVersion.current++;
      setResult(null);
      setLoading(false);
      setError(invalid ? "Choose valid dates and times in the displayed time zone." : "From must be earlier than or equal to To.");
      return null;
    }
    const normalized = new URLSearchParams(params);
    if (start) normalized.set("from", start);
    if (end) normalized.set("to", end);
    return normalized;
  }

  useEffect(() => {
    if (services.loading && environment) return;
    const next = buildInitialQuery(searchParams);
    setQuery(next);
    setError(null);
    const normalized = normalizeWindow(searchParams);
    if (!normalized) return;
    if (normalized.toString() !== searchParams.toString()) {
      setSearchParams(normalized, { replace: true });
      return;
    }
    if (state?.submittedSearch || Object.entries(next).some(([key, value]) => !["limit", "cursor"].includes(key) && value)) void loadSearch(next);
    else { requestVersion.current++; setResult(null); setLoading(false); }
    return () => { requestVersion.current++; };
  }, [searchParams, state?.submittedSearch, environment ? services.loading : false]);

  function writeQueryToUrl(nextQuery: StudioTaskSearchQuery) {
    const nextParams = new URLSearchParams();
    if (environment) nextParams.set("environment", environment);
    for (const [key, value] of Object.entries(nextQuery)) {
      if (key !== "cursor" && key !== "limit" && typeof value === "string" && value.trim()) {
        nextParams.set(key, value.trim());
      }
    }
    const normalized = normalizeWindow(nextParams);
    if (!normalized) return;
    if (normalized.toString() === searchParams.toString()) void loadSearch(buildInitialQuery(normalized));
    // A submitted empty form and an idle search page share the same URL.
    else setSearchParams(normalized, { state: { submittedSearch: true } });
  }

  async function loadSearch(nextQuery: StudioTaskSearchQuery) {
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    try {
      const ids = services.services.filter((service) => service.environment === environment && (!nextQuery.service_id || service.service_id === nextQuery.service_id)).map((service) => service.service_id);
      const scoped = environment ? await scopedResults(ids, nextQuery.cursor, nextQuery.limit || 50, (serviceId, cursor) => {
        if (version !== requestVersion.current) return Promise.resolve({ items: [] });
        return searchTasks({ ...nextQuery, service_id: serviceId, cursor, limit: 50 });
      }, (item) => `${item.last_seen_at || ""}|${item.task_id}`) : null;
      const payload = scoped || await searchTasks(nextQuery);
      if (version !== requestVersion.current) return;
      if (scoped?.errors.length) {
        const details = scoped.errors.map((item) => `${item.service_id}: ${item.detail}`).join("; ");
        if (!scoped.scanned_services.length) throw new Error(`Search unavailable: ${details}`);
        setError(`Partial search: ${details}`);
      }
      setResult((current) =>
        nextQuery.cursor && current
          ? {
              count: current.count + payload.count,
              items: [...current.items, ...payload.items],
              next_cursor: payload.next_cursor || null,
            }
          : payload,
      );
    } catch (fetchError) {
      if (version !== requestVersion.current) return;
      setError(fetchError instanceof Error ? fetchError.message : "Unable to search tasks.");
      if (!nextQuery.cursor) {
        setResult(null);
      }
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    writeQueryToUrl(query);
  }

  function clearSearch() {
    requestVersion.current++;
    setLoading(false);
    const nextQuery = buildInitialQuery(new URLSearchParams());
    setQuery(nextQuery);
    setSearchParams(environment ? new URLSearchParams({ environment }) : new URLSearchParams());
    setResult(null);
    setError(null);
  }

  const additionalFilters = [query.correlation_id, query.status, query.stage, query.from, query.to].filter(Boolean).length;
  return (
    <div className="studio-stack-lg">
      {error ? <NoticeBanner tone="error"><span role="alert">{error}</span></NoticeBanner> : null}

      <SectionCard
        title="Task Search"
        subtitle={`Find a task by its ID, correlation, status or time window. Local time zone: ${Intl.DateTimeFormat().resolvedOptions().timeZone}.`}
        action={
          backServiceId ? (
            <Link to={`/services/${encodeURIComponent(backServiceId)}`} style={{ ...secondaryButtonStyle, textDecoration: "none" }}>
              <StudioIcon name="back" />
              Back to Service
            </Link>
          ) : undefined
        }
      >
        <form onSubmit={handleSubmit} className="studio-form-grid studio-form-grid--task-search">
          <label className="studio-filter-field">
            <span>Service ID</span>
            <input
              value={query.service_id || ""}
              onChange={(event) => setQuery((current) => ({ ...current, service_id: event.target.value }))}
              placeholder="service_id"
              style={inputStyle}
            />
          </label>
          <label className="studio-filter-field">
            <span>Task ID</span>
            <input
              value={query.task_id || ""}
              onChange={(event) => setQuery((current) => ({ ...current, task_id: event.target.value }))}
              placeholder="task_id"
              style={inputStyle}
            />
          </label>
          <details className="studio-search-options">
            <summary>More filters{additionalFilters ? ` (${additionalFilters} set)` : ""}</summary>
            <div className="studio-form-grid studio-form-grid--triple">
              <label className="studio-filter-field">
                <span>Correlation ID</span>
                <input
                  value={query.correlation_id || ""}
                  onChange={(event) => setQuery((current) => ({ ...current, correlation_id: event.target.value }))}
                  placeholder="correlation_id"
                  style={inputStyle}
                />
              </label>
              <label className="studio-filter-field">
                <span>Status</span>
                <input
                  value={query.status || ""}
                  onChange={(event) => setQuery((current) => ({ ...current, status: event.target.value }))}
                  placeholder="status"
                  style={inputStyle}
                />
              </label>
              <label className="studio-filter-field">
                <span>Stage</span>
                <input
                  value={query.stage || ""}
                  onChange={(event) => setQuery((current) => ({ ...current, stage: event.target.value }))}
                  placeholder="stage"
                  style={inputStyle}
                />
              </label>
              <label className="studio-filter-field">
                <span>From (local time)</span>
                <input
                  type="datetime-local"
                  step="any"
                  value={localField(query.from)}
                  onChange={(event) => setQuery((current) => ({ ...current, from: event.target.value }))}
                  style={inputStyle}
                />
              </label>
              <label className="studio-filter-field">
                <span>To (local time)</span>
                <input
                  type="datetime-local"
                  step="any"
                  value={localField(query.to)}
                  onChange={(event) => setQuery((current) => ({ ...current, to: event.target.value }))}
                  style={inputStyle}
                />
              </label>
            </div>
          </details>
          <div className="studio-search-actions">
            <button type="button" style={secondaryButtonStyle} onClick={() => {
              const saved = Array.from(new Set([...savedSearches, searchParams.toString()])).filter(Boolean).slice(-10);
              setSavedSearches(saved); try { localStorage.setItem("studio:saved-searches", JSON.stringify(saved)); } catch { setError("Browser storage is unavailable."); }
            }} disabled={!searchParams.toString()}>Save search</button>
            <button type="submit" style={primaryButtonStyle}>
              <StudioIcon name="search" />
              Search
            </button>
            <button type="button" onClick={clearSearch} style={secondaryButtonStyle}>
              <StudioIcon name="clear" />
              Clear
            </button>
          </div>
        </form>

        {savedSearches.length ? <label className="studio-filter-field"><span>Saved searches</span><select style={inputStyle} value="" onChange={(event) => setSearchParams(new URLSearchParams(event.target.value))}><option value="">Load a saved search</option>{savedSearches.map((saved) => <option key={saved} value={saved}>{Array.from(new URLSearchParams(saved), ([name, value]) => `${name}=${value}`).join(" · ")}</option>)}</select></label> : null}
        {loading ? <p style={mutedTextStyle}>Searching retained task summaries...</p> : null}
        {!loading && result ? (
          <div className="studio-stack-md">
            <section className="studio-subcard" style={{ padding: 16 }}>
              Matches: <strong>{result.items.length}</strong>
            </section>
            {!result.items.length ? <p style={mutedTextStyle}>No retained task matches found.</p> : null}
            {result.items.map((item) => (
              <article
                key={`${item.service_id}-${item.task_id}`}
                className="studio-subcard"
                style={{ borderRadius: 14, padding: 14, display: "grid", gap: 6 }}
              >
                <strong>{item.service_name}</strong>
                <span className="studio-inline-meta" style={{ fontSize: 13 }}>
                  {item.service_id} · {item.environment}
                </span>
                <span className="studio-inline-meta" style={{ fontSize: 13 }}>
                  task={item.task_id}
                  {item.correlation_id ? ` · correlation=${item.correlation_id}` : ""}
                </span>
                {item.status || item.stage ? (
                  <div className="studio-chip-row">
                    {item.status ? <span className={`studio-task-chip studio-task-chip--${item.status}`}>{item.status}</span> : null}
                    {item.stage ? <span className="studio-task-chip">Stage: {item.stage}</span> : null}
                  </div>
                ) : null}
                <span className="studio-inline-meta" style={{ fontSize: 13 }}>
                  last seen: {item.last_seen_at ? new Date(item.last_seen_at).toLocaleString() : "unknown"}
                </span>
                {item.source === "loki_fallback" ? (
                  <p style={{ ...mutedTextStyle, margin: 0 }}>
                    Task not found in the recent index — result sourced from Loki log metadata.
                  </p>
                ) : null}
                <Link to={`/tasks/${encodeURIComponent(item.service_id)}/${encodeURIComponent(item.task_id)}`} style={{ ...secondaryButtonStyle, textDecoration: "none", width: "fit-content" }}>
                  <StudioIcon name="open" />
                  Open Task Detail
                </Link>
              </article>
            ))}
            {result.next_cursor ? (
              <button
                type="button"
                onClick={() => void loadSearch({ ...buildInitialQuery(searchParams), cursor: result.next_cursor || null })}
                style={secondaryButtonStyle}
              >
                <StudioIcon name="next" />
                Load Next Page
              </button>
            ) : null}
          </div>
        ) : null}
      </SectionCard>
    </div>
  );
}
