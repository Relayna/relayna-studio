import type { ReactNode } from "react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import {
  createService,
  deleteService,
  listServices,
  refreshService,
  runHealthCheck,
  serviceToDraft,
  updateService,
  updateServiceStatus,
} from "./api";
import type { ServiceDraft, ServiceRecord, ServiceStatus } from "./types";

type ServicesContextValue = {
  services: ServiceRecord[];
  servicesById: Map<string, ServiceRecord>;
  loading: boolean;
  updatedAt: string | null;
  error: string | null;
  mutationError: string | null;
  notice: string | null;
  emptyDraft: ServiceDraft;
  serviceToDraft: typeof serviceToDraft;
  reload: (preferredServiceId?: string | null) => Promise<void>;
  create: (draft: ServiceDraft) => Promise<ServiceRecord>;
  update: (serviceId: string, draft: ServiceDraft) => Promise<ServiceRecord>;
  refresh: (serviceId: string) => Promise<ServiceRecord>;
  runHealthCheck: (serviceId: string) => Promise<ServiceRecord>;
  updateStatus: (serviceId: string, status: ServiceStatus) => Promise<ServiceRecord>;
  remove: (serviceId: string) => Promise<void>;
  clearMessages: () => void;
};

const emptyDraft: ServiceDraft = {
  service_id: "",
  name: "",
  base_url: "https://service.example.test",
  environment: "dev",
  tags: "",
  auth_mode: "internal_network",
  log_provider: "",
  log_base_url: "",
  log_tenant_id: "",
  log_service_label_key: "",
  log_service_label_value: "",
  log_app_label_key: "",
  log_service_selector_labels: "",
  log_source_label: "",
  log_pod_label: "pod",
  log_pod_match_mode: "exact",
  log_pod_value_template: "{pod}",
  log_task_id_label: "",
  log_correlation_id_label: "",
  log_level_label: "",
  log_task_match_mode: "label",
  log_task_match_template: "",
  metrics_provider: "",
  metrics_base_url: "",
  metrics_namespace: "",
  metrics_service_label_key: "",
  metrics_service_label_value: "",
  metrics_service_selector_labels: "",
  metrics_runtime_service_label_value: "",
  metrics_namespace_label: "namespace",
  metrics_pod_label: "pod",
  metrics_container_label: "container",
  metrics_step_seconds: "30",
  metrics_task_window_padding_seconds: "120",
  trace_provider: "",
  trace_base_url: "",
  trace_public_base_url: "",
  trace_tenant_id: "",
  trace_query_path: "/api/traces/{trace_id}",
};

const ServicesContext = createContext<ServicesContextValue | null>(null);
const SERVICE_REFRESH_INTERVAL_MS = 60_000;

type InFlightServicesRequest = {
  background: boolean;
  promise: Promise<ServiceRecord[]>;
  token: number;
};

export function StudioServicesProvider({ children }: { children: ReactNode }) {
  const [services, setServices] = useState<ServiceRecord[]>([]);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const mountedRef = useRef(false);
  const reloadInFlightRef = useRef<InFlightServicesRequest | null>(null);
  const latestRequestTokenRef = useRef(0);

  function reportMutationError(fetchError: unknown, fallback: string) {
    setNotice(null);
    setMutationError(fetchError instanceof Error ? fetchError.message : fallback);
  }

  const loadServices = useCallback(async (mode: "reload" | "poll" | "mutation" | "health" = "reload") => {
    const currentRequest = reloadInFlightRef.current;
    const background = mode === "poll";
    if (currentRequest && (background || (mode === "reload" && !currentRequest.background))) {
      // Only the health-check caller needs a rejected promise. The shared
      // read already reports a registry error to ordinary reloads and polls.
      return currentRequest.promise.catch(() => []);
    }

    const token = latestRequestTokenRef.current + 1;
    latestRequestTokenRef.current = token;

    const request = (async () => {
      if (!background && mountedRef.current) {
        setLoading(true);
      }
      try {
        const payload = await listServices();
        const nextServices = payload?.services;
        if (!Array.isArray(nextServices) || nextServices.some((service) => typeof service?.service_id !== "string" || !service.service_id)) {
          throw new Error("Invalid service list returned by the registry.");
        }
        const isLatestRequest = latestRequestTokenRef.current === token;
        if (mountedRef.current && isLatestRequest) {
          setServices(nextServices);
          setUpdatedAt(new Date().toISOString());
          setError(null);
        }
        if (mode === "health" && !isLatestRequest) throw new Error("The health refresh was superseded. Please retry.");
        return nextServices;
      } catch (fetchError) {
        if (
          mountedRef.current &&
          latestRequestTokenRef.current === token
        ) {
          setError(fetchError instanceof Error ? fetchError.message : "Unable to load services.");
        }
        if (mode === "health") throw fetchError;
        return [];
      } finally {
        const isCurrentRequest = reloadInFlightRef.current?.token === token;
        if (!background && mountedRef.current && isCurrentRequest) {
          setLoading(false);
        }
        if (isCurrentRequest) {
          reloadInFlightRef.current = null;
        }
      }
    })();

    reloadInFlightRef.current = { background, promise: request, token };
    return request;
  }, []);

  const reload = useCallback(
    async (_preferredServiceId?: string | null) => {
      await loadServices();
    },
    [loadServices],
  );

  useEffect(() => {
    mountedRef.current = true;
    void loadServices();

    const intervalId = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadServices("poll");
    }, SERVICE_REFRESH_INTERVAL_MS);

    return () => {
      mountedRef.current = false;
      window.clearInterval(intervalId);
    };
  }, [loadServices]);

  const value = useMemo<ServicesContextValue>(
    () => ({
      services,
      servicesById: new Map(services.map((service) => [service.service_id, service])),
      loading,
      updatedAt,
      error,
      mutationError,
      notice,
      emptyDraft,
      serviceToDraft,
      reload,
      async create(draft) {
        try {
          const saved = await createService(draft);
          setNotice(`Registered service '${saved.service_id}'.`);
          setMutationError(null);
          await loadServices("mutation");
          return saved;
        } catch (fetchError) {
          reportMutationError(fetchError, "Unable to register service.");
          throw fetchError;
        }
      },
      async update(serviceId, draft) {
        try {
          const saved = await updateService(serviceId, draft);
          setNotice(`Updated service '${saved.service_id}'.`);
          setMutationError(null);
          await loadServices("mutation");
          return saved;
        } catch (fetchError) {
          reportMutationError(fetchError, `Unable to update service '${serviceId}'.`);
          throw fetchError;
        }
      },
      async refresh(serviceId) {
        try {
          const saved = await refreshService(serviceId);
          setNotice(`Refreshed '${saved.service_id}'.`);
          setMutationError(null);
          await loadServices("mutation");
          return saved;
        } catch (fetchError) {
          reportMutationError(fetchError, `Unable to refresh service '${serviceId}'.`);
          throw fetchError;
        }
      },
      async runHealthCheck(serviceId) {
        try {
          await runHealthCheck(serviceId);
        } catch (fetchError) {
          reportMutationError(fetchError, `Unable to run health check for '${serviceId}'.`);
          throw fetchError;
        }
        setNotice(null);
        setMutationError(null);
        const updated = (await loadServices("health")).find((service) => service.service_id === serviceId);
        if (!updated) {
          const message = `Service '${serviceId}' was not found after health refresh.`;
          setMutationError(message);
          throw new Error(message);
        }
        setNotice(`Ran health check for '${serviceId}'.`);
        return updated;
      },
      async updateStatus(serviceId, status) {
        try {
          const saved = await updateServiceStatus(serviceId, status);
          setNotice(`Marked '${serviceId}' as ${status}.`);
          setMutationError(null);
          await loadServices("mutation");
          return saved;
        } catch (fetchError) {
          reportMutationError(fetchError, `Unable to update service '${serviceId}'.`);
          throw fetchError;
        }
      },
      async remove(serviceId) {
        try {
          await deleteService(serviceId);
          setNotice(`Deleted service '${serviceId}'.`);
          setMutationError(null);
          await loadServices("mutation");
        } catch (fetchError) {
          reportMutationError(fetchError, `Unable to delete service '${serviceId}'.`);
          throw fetchError;
        }
      },
      clearMessages() {
        setMutationError(null);
        setNotice(null);
      },
    }),
    [services, loading, updatedAt, error, mutationError, notice, reload, loadServices],
  );

  return <ServicesContext.Provider value={value}>{children}</ServicesContext.Provider>;
}

export function useStudioServices() {
  const context = useContext(ServicesContext);
  if (!context) {
    throw new Error("useStudioServices must be used within StudioServicesProvider.");
  }
  return context;
}
