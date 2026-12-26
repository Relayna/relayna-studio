import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Link } from "../scoped-link";

import { useStudioServices } from "../services-context";
import type { ServiceRecord } from "../types";
import {
  EmptyState,
  HealthBadge,
  MetricCard,
  NoticeBanner,
  SectionCard,
  StudioIcon,
  formatTimestamp,
  secondaryButtonStyle,
} from "../ui";

const incidentStatuses = new Set(["degraded", "stale", "unreachable"]);
const incidentPreviewSize = 50;

export function OverviewPage() {
  const servicesState = useStudioServices();
  const [searchParams] = useSearchParams();
  const environment = searchParams.get("environment") || "";
  const scopedServices = environment
    ? servicesState.services.filter((service) => service.environment === environment)
    : servicesState.services;
  const hasSnapshot = Boolean(servicesState.updatedAt);
  const incidents = scopedServices.filter((service) =>
    incidentStatuses.has(service.health?.overall_status || "unknown"),
  );
  const healthy = scopedServices.filter((service) => service.health?.overall_status === "healthy").length;
  const unknown = scopedServices.filter((service) => {
    const status = service.health?.overall_status;
    return !status || status === "unknown";
  }).length;

  return (
    <div className="studio-stack-lg">
      {servicesState.error ? (
        <NoticeBanner tone="error">
          <div role="alert">
            <strong>{hasSnapshot ? "Service health may be stale" : "Service health unavailable"}</strong>
            <p>{servicesState.error}</p>
            {hasSnapshot ? <p>Showing the last successful registry refresh from {formatTimestamp(servicesState.updatedAt)}.</p> : null}
          </div>
          <button type="button" style={secondaryButtonStyle} disabled={servicesState.loading} onClick={() => void servicesState.reload()}>
            Retry registry
          </button>
        </NoticeBanner>
      ) : null}

      <section className="studio-operations-header" aria-labelledby="operations-title">
        <div>
          <p className="studio-page-eyebrow">Operational overview</p>
          <h1 id="operations-title">What needs attention now</h1>
          <p>
            {environment ? `Environment: ${environment}. ` : "All environments. "}
            Services with degraded, stale, or unreachable health appear first.
          </p>
        </div>
        <div className="inbox-actions">
          <Link to="/incidents" className="studio-button-link studio-button-link--primary">Open Incident Inbox</Link>
          <Link to="/failed-tasks" className="studio-button-link">
            <StudioIcon name="dlq" />
            Investigate failed tasks
          </Link>
        </div>
      </section>

      {hasSnapshot ? (
        <div className="studio-metrics-grid studio-metrics-grid--4 studio-metrics-grid--compact">
          <MetricCard label="Scoped services" value={String(scopedServices.length)} className="studio-metric-card--compact" />
          <MetricCard label="Needs attention" value={String(incidents.length)} className="studio-metric-card--compact" />
          <MetricCard label="Healthy" value={String(healthy)} className="studio-metric-card--compact" />
          <MetricCard label="Unknown" value={String(unknown)} className="studio-metric-card--compact" />
        </div>
      ) : null}

      <SectionCard
        title="Service incidents"
        subtitle="Runtime health signals ordered for operator triage."
        className="studio-section-card--compact"
        action={
          <Link to="/services" style={{ ...secondaryButtonStyle, textDecoration: "none" }}>
            Manage registry
          </Link>
        }
      >
        {servicesState.loading ? <p role="status">Loading service health…</p> : null}
        {hasSnapshot && !servicesState.loading && !servicesState.error && !incidents.length ? (
          <EmptyState
            title="No active service incidents"
            body="No degraded, stale, or unreachable services are visible in the selected environment."
          />
        ) : null}
        {incidents.length ? <IncidentList key={environment} incidents={incidents} /> : null}
      </SectionCard>
    </div>
  );
}

function IncidentList({ incidents }: { incidents: ServiceRecord[] }) {
  const [expanded, setExpanded] = useState(false);
  const canExpand = incidents.length > incidentPreviewSize;
  const visible = canExpand && !expanded ? incidents.slice(0, incidentPreviewSize) : incidents;

  return (
    <>
      {canExpand ? (
        <div className="inbox-actions">
          <span role="status">
            Showing {visible.length} of {incidents.length} incidents.
            {!expanded && " Show all to search every incident with browser Find."}
          </span>
          <button
            type="button"
            style={secondaryButtonStyle}
            aria-expanded={expanded}
            aria-controls="service-incidents"
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? `Show first ${incidentPreviewSize} incidents` : "Show all incidents"}
          </button>
        </div>
      ) : null}
      <div id="service-incidents" className="studio-incident-list">
        {visible.map((service) => (
          <article key={service.service_id} className="studio-incident-row">
            <div>
              <strong>{service.name}</strong>
              <span>{service.environment} · {service.service_id}</span>
            </div>
            <HealthBadge status={service.health?.overall_status || "unknown"} />
            <span className="studio-inline-meta">
              Checked {formatTimestamp(service.health?.last_checked_at)}
            </span>
            <Link
              to={`/services/${encodeURIComponent(service.service_id)}`}
              className="studio-button-link"
            >
              Open service
            </Link>
          </article>
        ))}
      </div>
    </>
  );
}
