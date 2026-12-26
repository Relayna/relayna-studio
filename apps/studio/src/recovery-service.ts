import type { ServiceRecord } from "./types";
import { supportsCapability } from "./ui";

export function supportsRecovery(service: ServiceRecord | undefined, environment: string): service is ServiceRecord {
  return !!service && (!environment || service.environment === environment) &&
    service.status !== "disabled" && service.auth_mode === "internal_network" &&
    supportsCapability(service.capabilities, "failed_tasks.detail") &&
    supportsCapability(service.capabilities, "failed_tasks.retry");
}
