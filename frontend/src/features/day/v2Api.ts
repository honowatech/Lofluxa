/**
 * Routes multi-jours de l'addendum V2 consommées par la Journée (CONTRATS §9.2, lot V5) :
 *   GET  /availability/periods?resource=truck|driver&from=&to=  → Page[AvailabilityPeriodOut] (RJ-02)
 *   GET  /orders/to-replan?day=                                  → Page[OrderOut + origin_day, age_days, reason] (RJ-04)
 *   POST /orders/replan {order_ids, day}                         → commandes reconfirmées sur `day`
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, fetchAll, type ApiError } from "@/lib/api";
import { dayBoundsUtc } from "@/lib/format";
import type {
  AvailabilityPeriodOut,
  IsoDate,
  OrderToReplanOut,
  OrdersReplanIn,
  PeriodResource,
} from "@/lib/types";

/** Indisponibilités qui touchent le jour (début avant la fin du jour, fin ouverte ou après son début). */
export function usePeriods(resource: PeriodResource, day: IsoDate, enabled = true) {
  const { from, to } = dayBoundsUtc(day);
  return useQuery<AvailabilityPeriodOut[], ApiError>({
    queryKey: ["/availability/periods", resource, day],
    enabled,
    queryFn: ({ signal }) =>
      fetchAll<AvailabilityPeriodOut>("/availability/periods", { resource, from, to }, signal),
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
  return useMutation<unknown, ApiError, OrdersReplanIn>({
    mutationFn: (body) => api<unknown>("/orders/replan", { method: "POST", body }),
    onSuccess: () =>
      Promise.all(
        [["/orders/to-replan"], ["/orders"], ["/availability/summary"], ["/dashboard"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
