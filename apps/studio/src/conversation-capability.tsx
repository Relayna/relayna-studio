import type { ServiceRecord } from "./types";

export function serviceProfile(service: ServiceRecord | undefined) {
  const capabilities = service?.capabilities;
  const flags = capabilities?.feature_flags;
  const profile = capabilities?.service_profile;
  if (!Array.isArray(flags) || !flags.includes("relayna.service.v1") || !profile || typeof profile !== "object") return null;
  const { version, backend, mode, output, side_effects, cancellation } = profile as Record<string, unknown>;
  if (version !== "1.0" || capabilities?.topology_kind !== backend ||
      (backend !== "spooltail" && backend !== "rabbitmq_redis") ||
      (mode !== "standard" && mode !== "interactive" && mode !== "conversational") ||
      (output !== "text" && output !== "sources") || (side_effects !== "read_only" && side_effects !== "external") ||
      typeof cancellation !== "boolean" || cancellation !== flags.includes("relayna.cancel.v1") ||
      (mode !== "standard") !== flags.includes("relayna.interactions.v1") ||
      (mode === "conversational") !== flags.includes("relayna.conversation.v1")) return null;
  const provider = backend === "spooltail" ? "Spooltail" : "RabbitMQ + Redis";
  const label = mode[0].toUpperCase() + mode.slice(1) + " · " + provider;
  return { label, mode, output, side_effects, cancellation };
}

export function ConversationCapability({ service, compact = false }: { service: ServiceRecord; compact?: boolean }) {
  const profile = serviceProfile(service);
  if (!profile) return <ConversationSettings service={service} compact={compact} />;
  if (compact) return <span className="studio-inline-meta">{profile.label}</span>;
  return (
    <>
      <div className="studio-subcard" style={{ padding: 14 }}>
        <strong>{profile.label}</strong>
        <div className="studio-inline-meta">
          {profile.output === "text" ? "Text" : "Sources"} · {profile.side_effects === "external" ? "External side effects" : "Read only"}
          {profile.cancellation && " · Graceful cancellation in the originating client"}
        </div>
      </div>
      {profile.mode === "conversational" && <ConversationSettings service={service} />}
    </>
  );
}

function ConversationSettings({ service, compact = false }: { service: ServiceRecord; compact?: boolean }) {
  const flags = service.capabilities?.feature_flags;
  if (!Array.isArray(flags) || !flags.includes("relayna.conversation.v1")) return null;
  if (compact) return <span className="studio-inline-meta">Conversation v1</span>;

  // Older registries retain the flag but omit the optional descriptor.
  const descriptor = service.capabilities?.conversation;
  const data = descriptor && typeof descriptor === "object" ? descriptor as Record<string, unknown> : {};
  const { strategy, output, side_effects, natural_language, streaming, revisions } = data;
  const valid = data.version === "1.0" && typeof strategy === "string" &&
    ["live", "reexecute", "incremental", "postprocess", "clarify", "read_only"].includes(strategy) &&
    (output === "text" || output === "sources") && (side_effects === "external" || side_effects === "read_only") &&
    [natural_language, streaming, revisions].every((value) => typeof value === "boolean");

  return (
    <div className="studio-subcard" style={{ padding: 14 }}>
      <strong>Conversation v1 advertised</strong>
      <div className="studio-inline-meta">
        {valid ? [
          strategy.replace("_", " "), output, side_effects === "external" ? "external side effects" : "read only",
          natural_language ? "messages" : "structured actions only",
          streaming ? "streaming" : "no streaming", revisions ? "revisions" : "no revisions",
        ].join(" · ") : "Conversation settings unavailable in the registry."}
      </div>
    </div>
  );
}
