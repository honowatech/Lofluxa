/**
 * Panne à quatre options et remise en service (addendum V2, CONTRATS §9.2, lot V4) :
 *   GET  /events/breakdown-options?trip_id=&occurred_at=&lat=&lon=  → les quatre options (`BreakdownOptionsOut`)
 *   POST /events/truck-breakdown  + option, location?, repair_delay_min?, transfer_truck_id?, compartment_map?,
 *                                   loss_reason?                    → `EventResultOut` (forme existante, hypothèse)
 *   POST /trucks/{id}/repaired    {occurred_at}                    → remise en service (RP-06)
 * `repair_delay_min` est aussi transmis à la lecture des options (hypothèse V6 : le délai saisi change les horaires
 * de RP-03) ; un serveur qui l'ignore renvoie ses propres horaires.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type ApiError } from "@/lib/api";
import type {
  BreakdownOptionOut,
  BreakdownOptionsOut,
  IsoDateTime,
  TruckBreakdownV2In,
  TruckRepairedIn,
  UUID,
} from "@/lib/types";

import type { EventResultOut } from "./api";

/** Accepte l'enveloppe `{trip_id, location, options}` ou un tableau nu d'options. */
export function normalizeBreakdownOptions(raw: unknown, tripId: UUID): BreakdownOptionsOut {
  if (Array.isArray(raw))
    return { trip_id: tripId, occurred_at: null, location: null, options: raw as BreakdownOptionOut[] };
  const body = (raw ?? {}) as Partial<BreakdownOptionsOut>;
  return {
    trip_id: body.trip_id ?? tripId,
    occurred_at: body.occurred_at ?? null,
    location: body.location ?? null,
    options: body.options ?? [],
  };
}

export function useBreakdownOptions(
  query: {
    tripId: UUID | null;
    occurredAt: IsoDateTime | null;
    location: { lat: number; lon: number } | null;
    repairDelayMin: number | null;
  },
  enabled = true,
) {
  return useQuery<BreakdownOptionsOut, ApiError>({
    queryKey: ["/events/breakdown-options", query],
    enabled: enabled && !!query.tripId,
    staleTime: 0,
    queryFn: async ({ signal }) =>
      normalizeBreakdownOptions(
        await api<unknown>("/events/breakdown-options", {
          query: {
            trip_id: query.tripId,
            occurred_at: query.occurredAt ?? undefined,
            lat: query.location?.lat,
            lon: query.location?.lon,
            repair_delay_min: query.repairDelayMin ?? undefined,
          },
          signal,
        }),
        query.tripId as UUID,
      ),
  });
}

function useAfterBreakdown() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      ["/events", "/plans", "/loadings", "/stock", "/dashboard", "/trucks", "/availability"].map((key) =>
        client.invalidateQueries({ queryKey: [key] }),
      ),
    );
}

export function useDeclareBreakdown() {
  const after = useAfterBreakdown();
  return useMutation<EventResultOut, ApiError, TruckBreakdownV2In>({
    mutationFn: (body) => api<EventResultOut>("/events/truck-breakdown", { method: "POST", body }),
    onSuccess: after,
  });
}

export function useTruckRepaired() {
  const after = useAfterBreakdown();
  return useMutation<unknown, ApiError, { truckId: UUID } & TruckRepairedIn>({
    mutationFn: ({ truckId, ...body }) =>
      api<unknown>(`/trucks/${truckId}/repaired`, { method: "POST", body }),
    onSuccess: after,
  });
}
