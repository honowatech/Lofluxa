/**
 * Routes multi-jours de l'addendum V2 consommées par la Journée (lot V5) :
 *   GET  /availability/periods?resource=truck|driver&from=&to=  → Page[PeriodOut] (RJ-02 ; `from`, `to` : jours)
 *   GET  /orders/to-replan?day=                                  → Page[OrderToReplanOut] (RJ-04)
 *   POST /orders/replan {order_ids, day}                         → ReplanOut (résultat par commande)
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, fetchAll, type ApiError } from "@/lib/api";
import type {
  AvailabilityPeriodOut,
  IsoDate,
  OrderToReplanOut,
  OrdersReplanIn,
  OrdersReplanOut,
  PeriodResource,
} from "@/lib/types";

/** Indisponibilités qui recouvrent le jour (journée locale : le serveur prend des jours, bornes incluses). */
export function usePeriods(resource: PeriodResource, day: IsoDate, enabled = true) {
  return useQuery<AvailabilityPeriodOut[], ApiError>({
    queryKey: ["/availability/periods", resource, day],
    enabled,
    queryFn: ({ signal }) =>
      fetchAll<AvailabilityPeriodOut>("/availability/periods", { resource, from: day, to: day }, signal),
  });
}

export function useToReplan(day: IsoDate, enabled = true) {
  return useQuery<OrderToReplanOut[], ApiError>({
    queryKey: ["/orders/to-replan", day],
    enabled,
    queryFn: ({ signal }) => fetchAll<OrderToReplanOut>("/orders/to-replan", { day }, signal),
  });
}

export function useReplanOrders() {
  const client = useQueryClient();
  return useMutation<OrdersReplanOut, ApiError, OrdersReplanIn>({
    mutationFn: (body) => api<OrdersReplanOut>("/orders/replan", { method: "POST", body }),
    onSuccess: () =>
      Promise.all(
        [["/orders/to-replan"], ["/orders"], ["/availability/summary"], ["/dashboard"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
