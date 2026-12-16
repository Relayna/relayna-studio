import type { ServiceRecord } from "./types";

export function ConversationCapability({ service, compact = false }: { service: ServiceRecord; compact?: boolean }) {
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
