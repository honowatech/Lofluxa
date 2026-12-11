/**
 * Panne à quatre options et remise en service (addendum V2, lot V4) :
 *   GET  /events/breakdown-options?trip_id=&occurred_at=&lat=&lon=&repair_delay_min=
 *                                   → `BreakdownOptionsOut` (tournée, lieu, produit à bord, quatre options)
 *   POST /events/truck-breakdown  + option, location?, repair_delay_min?, transfer_truck_id?, compartment_map?,
 *                                   loss_reason?                    → `EventResultOut`
 *   POST /trucks/{id}/repaired    {occurred_at?, comment?}         → `TruckRepairedOut` (RP-06)
 * `repair_delay_min` à la lecture des options recalcule les horaires de RP-03.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type ApiError } from "@/lib/api";
import type {
  BreakdownOptionsOut,
  IsoDateTime,
  TruckBreakdownV2In,
  TruckRepairedIn,
  TruckRepairedOut,
  UUID,
} from "@/lib/types";

import type { EventResultOut } from "./api";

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
    queryFn: ({ signal }) =>
      api<BreakdownOptionsOut>("/events/breakdown-options", {
        query: {
          trip_id: query.tripId,
          occurred_at: query.occurredAt ?? undefined,
          lat: query.location?.lat,
          lon: query.location?.lon,
          repair_delay_min: query.repairDelayMin ?? undefined,
        },
        signal,
      }),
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
  return useMutation<TruckRepairedOut, ApiError, { truckId: UUID } & TruckRepairedIn>({
    mutationFn: ({ truckId, ...body }) =>
      api<TruckRepairedOut>(`/trucks/${truckId}/repaired`, { method: "POST", body }),
    onSuccess: after,
  });
}
