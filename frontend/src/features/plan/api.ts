/** Appels à l'API des plans (spec §9) : lectures par TanStack Query, écritures en fonctions simples. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api, fetchAll } from "@/lib/api";
import type { IsoDate } from "@/lib/types";

import { opRequest } from "./edits";
import type {
  DriverDay,
  EditOp,
  Plan,
  PlanEvent,
  PlanSummary,
  PlanVersion,
  TaskAccepted,
  TaskStatus,
  TruckDay,
} from "./types";

/** Rythme de relecture de la liste des plans du jour. */
export const PLANS_REFRESH_MS = 60_000;

export const planKeys = {
  all: ["plans"] as const,
  ofDay: (day: IsoDate) => ["plans", "day", day] as const,
  one: (id: string) => ["plans", "one", id] as const,
  versions: (id: string) => ["plans", "versions", id] as const,
  truckDays: (day: IsoDate) => ["plans", "truck-days", day] as const,
  driverDays: (day: IsoDate) => ["plans", "driver-days", day] as const,
};

/** Tous les plans du jour, toutes versions, du plus récent au plus ancien. */
export function usePlansOfDay(day: IsoDate) {
  return useQuery({
    queryKey: planKeys.ofDay(day),
    queryFn: ({ signal }) => fetchAll<PlanSummary>("/plans", { day }, signal),
    // Un événement du jour (panne, pénurie) peut publier une nouvelle version à tout moment.
    refetchInterval: PLANS_REFRESH_MS,
  });
}

export function usePlanQuery(planId: string | null) {
  return useQuery({
    queryKey: planKeys.one(planId ?? "none"),
    queryFn: ({ signal }) => api<Plan>(`/plans/${planId}`, { signal }),
    enabled: !!planId,
  });
}

export function useVersions(planId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: planKeys.versions(planId ?? "none"),
    queryFn: ({ signal }) => fetchAll<PlanVersion>(`/plans/${planId}/versions`, {}, signal),
    enabled: enabled && !!planId,
  });
}

/** Camions et chauffeurs du jour, avec leur caractère affectable (RM-03, RM-04) : listes du changement d'affectation. */
export function useTruckDays(day: IsoDate, enabled: boolean) {
  return useQuery({
    queryKey: planKeys.truckDays(day),
    queryFn: ({ signal }) => fetchAll<TruckDay>("/availability/trucks", { day }, signal),
    enabled,
    staleTime: 60_000,
  });
}
export function useDriverDays(day: IsoDate, enabled: boolean) {
  return useQuery({
    queryKey: planKeys.driverDays(day),
    queryFn: ({ signal }) => fetchAll<DriverDay>("/availability/drivers", { day }, signal),
    enabled,
    staleTime: 60_000,
  });
}

/** Événements du jour qui font naître une nouvelle version du plan (F6) : panne, chauffeur indisponible, pénurie. */
export const DISRUPTION_TYPES = ["truck_breakdown", "driver_unavailable", "product_shortage"] as const;

/**
 * Événement à l'origine d'une version brouillon (`GET /events?plan_id=&day=`) : `null` si la version vient d'une
 * modification manuelle. Lu seulement pour un brouillon issu d'une version publiée (version > 1).
 */
export function useOriginEvent(plan: Pick<Plan, "id" | "day" | "status" | "kind" | "version">) {
  const enabled = plan.status === "draft" && plan.kind === "computed" && plan.version > 1;
  return useQuery({
    queryKey: ["plans", "origin-event", plan.id],
    queryFn: async ({ signal }) => {
      const events = await fetchAll<PlanEvent>(
        "/events",
        { plan_id: plan.id, day: plan.day, type: [...DISRUPTION_TYPES] },
        signal,
      );
      // Le plus ancien : celui qui a créé la version (la liste est du plus récent au plus ancien).
      return events.at(-1) ?? null;
    },
    enabled,
    staleTime: 60_000,
  });
}

export const sendEdit = (planId: string, op: EditOp): Promise<Plan> => {
  const { path, body } = opRequest(planId, op);
  return api<Plan>(path, { method: "POST", body });
};
export const publishPlan = (planId: string) => api<Plan>(`/plans/${planId}/publish`, { method: "POST" });
export const recomputePlan = (planId: string, params?: Record<string, number>) =>
  api<TaskAccepted>(`/plans/${planId}/recompute`, {
    method: "POST",
    ...(params ? { body: { params } } : {}),
  });
export const getTask = (taskId: string, signal?: AbortSignal) =>
  api<TaskStatus>(`/tasks/${taskId}`, { signal });
export const restoreVersion = (planId: string, version: number) =>
  api<Plan>(`/plans/${planId}/versions/${version}/restore`, { method: "POST" });
export const postponeOrder = (orderId: string) => api(`/orders/${orderId}/postpone`, { method: "POST" });

/** Range dans le cache un plan renvoyé par une écriture et périme les listes qui en dépendent. */
export function usePlanCache() {
  const client = useQueryClient();
  return useCallback(
    (plan: Plan) => {
      client.setQueryData(planKeys.one(plan.id), plan);
      void client.invalidateQueries({ queryKey: planKeys.ofDay(plan.day) });
      void client.invalidateQueries({ queryKey: ["plans", "versions"] });
    },
    [client],
  );
}
