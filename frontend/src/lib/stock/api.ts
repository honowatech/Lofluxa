/**
 * Accès aux routes « stock dans le temps » et « produit à bord » (addendum V2, CONTRATS §9.2, lots V1 et V4).
 * Partagé par la page Stocks, le Suivi des livraisons et la Journée (alertes RS-12) : rien ici n'appartient à
 * un écran. Types : `@/lib/types` (temporaires, `v2.ts`, à remplacer par les types générés à l'intégration).
 *
 *   GET  /stock/depots?at=                                 → Page[StockDepotOut]
 *   GET  /stock/movements?depot_id=&product_id=&truck_id=&kind=&from=&to= → Page[StockMovementOut]
 *   POST /stock/counts            {depot_id, product_id, movable_l, occurred_at?}   → {movement_id, variance_l}
 *   POST /stock/receipts          {depot_id, product_id, volume_l, expected_at}     → StockMovementOut (planned)
 *   POST /stock/receipts/{id}/confirm {volume_l, occurred_at}                       → StockMovementOut (done)
 *   POST /stock/movements/{id}/cancel {reason}                                      → StockMovementOut (adjustment)
 *   GET  /stock/on-board?at=&truck_id=&unsettled=          → Page[OnBoardOut]
 *   POST /trucks/{id}/on-board/settle {outcome, …}         → mouvements + événement `on_board_outcome`
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import type { ApiError } from "@/lib/api/errors";
import { fetchAll } from "@/lib/api/pagination";
import type {
  IsoDateTime,
  OnBoardOut,
  OnBoardSettleIn,
  OnBoardSettleOut,
  Schema,
  StockCancelIn,
  StockCountIn,
  StockCountOut,
  StockDepotOut,
  StockMovementFilters,
  StockMovementOut,
  StockReceiptConfirmIn,
  StockReceiptIn,
  UUID,
} from "@/lib/types";

export const stockKeys = {
  all: ["/stock"] as const,
  depots: (at: IsoDateTime | null) => ["/stock", "depots", at] as const,
  movements: (filters: StockMovementFilters) => ["/stock", "movements", filters] as const,
  onBoard: (query: { at?: IsoDateTime | null; truckId?: UUID | null; unsettled?: boolean }) =>
    ["/stock", "on-board", query] as const,
};

/** Après toute écriture de stock : les trois stocks, l'historique, le produit à bord, alertes et journal. */
function useAfterStockWrite() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [["/stock"], ["/availability"], ["/dashboard"], ["/events"]].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
}

/* ------------------------------------------------------------------ trois stocks */

/** Stocks par (dépôt, produit) à l'instant `at` (UTC) ; `null` : maintenant (le serveur prend l'heure courante). */
export function useStockDepots(at: IsoDateTime | null, enabled = true) {
  return useQuery<StockDepotOut[], ApiError>({
    queryKey: stockKeys.depots(at),
    enabled,
    queryFn: ({ signal }) => fetchAll<StockDepotOut>("/stock/depots", { at: at ?? undefined }, signal),
  });
}

/* ------------------------------------------------------------------ mouvements */

export function useStockMovements(filters: StockMovementFilters, enabled = true) {
  return useQuery<StockMovementOut[], ApiError>({
    queryKey: stockKeys.movements(filters),
    enabled,
    queryFn: ({ signal }) =>
      fetchAll<StockMovementOut>("/stock/movements", { ...filters } as Record<string, string>, signal),
  });
}

/** Inventaire du déplaçable constaté (RS-01) ; la réponse porte l'écart d'inventaire (RS-02). */
export function useRecordCount() {
  const after = useAfterStockWrite();
  return useMutation<StockCountOut, ApiError, StockCountIn>({
    mutationFn: (body) => api<StockCountOut>("/stock/counts", { method: "POST", body }),
    onSuccess: after,
  });
}

/** Réception prévue (RS-03) : ne compte que dans les projections tant qu'elle n'est pas confirmée. */
export function useCreateReceipt() {
  const after = useAfterStockWrite();
  return useMutation<StockMovementOut, ApiError, StockReceiptIn>({
    mutationFn: (body) => api<StockMovementOut>("/stock/receipts", { method: "POST", body }),
    onSuccess: after,
  });
}

export function useConfirmReceipt() {
  const after = useAfterStockWrite();
  return useMutation<StockMovementOut, ApiError, { id: UUID } & StockReceiptConfirmIn>({
    mutationFn: ({ id, ...body }) =>
      api<StockMovementOut>(`/stock/receipts/${id}/confirm`, { method: "POST", body }),
    onSuccess: after,
  });
}

/** Annulation motivée (RS-05) : le serveur crée un mouvement `adjustment` qui référence l'annulé. */
export function useCancelMovement() {
  const after = useAfterStockWrite();
  return useMutation<StockMovementOut, ApiError, { id: UUID } & StockCancelIn>({
    mutationFn: ({ id, ...body }) =>
      api<StockMovementOut>(`/stock/movements/${id}/cancel`, { method: "POST", body }),
    onSuccess: after,
  });
}

/* ------------------------------------------------------------------ produit à bord */

export function useOnBoard(
  query: { at?: IsoDateTime | null; truckId?: UUID | null; unsettled?: boolean },
  enabled = true,
) {
  return useQuery<OnBoardOut[], ApiError>({
    queryKey: stockKeys.onBoard(query),
    enabled,
    queryFn: ({ signal }) =>
      fetchAll<OnBoardOut>(
        "/stock/on-board",
        {
          at: query.at ?? undefined,
          truck_id: query.truckId ?? undefined,
          unsettled: query.unsettled === undefined ? undefined : query.unsettled,
        },
        signal,
      ),
  });
}

/** Issue du produit à bord (RS-11) : retour en cuve, transbordement, perte, ou garder à bord. */
export function useSettleOnBoard() {
  const after = useAfterStockWrite();
  const client = useQueryClient();
  return useMutation<OnBoardSettleOut, ApiError, { truckId: UUID } & OnBoardSettleIn>({
    mutationFn: ({ truckId, ...body }) =>
      api<OnBoardSettleOut>(`/trucks/${truckId}/on-board/settle`, { method: "POST", body }),
    onSuccess: async () => {
      await after();
      await client.invalidateQueries({ queryKey: ["/loadings"] });
    },
  });
}

/* ------------------------------------------------------------------ référentiels utiles aux saisies */

export type DepotRef = Schema<"DepotOut">;
export type ProductRef = Schema<"ProductOut">;
export type TruckRef = Schema<"TruckOut">;

export function useDepotRefs(enabled = true) {
  return useQuery<DepotRef[], ApiError>({
    queryKey: ["/depots", "all"],
    enabled,
    queryFn: ({ signal }) => fetchAll<DepotRef>("/depots", { sort: "code" }, signal),
    staleTime: 60_000,
  });
}

export function useProductRefs(enabled = true) {
  return useQuery<ProductRef[], ApiError>({
    queryKey: ["/products", "all"],
    enabled,
    queryFn: ({ signal }) => fetchAll<ProductRef>("/products", { sort: "code" }, signal),
    staleTime: 60_000,
  });
}

/** Camions du référentiel, compartiments compris (transbordement : choix des compartiments d'arrivée). */
export function useTruckRefs(enabled = true) {
  return useQuery<TruckRef[], ApiError>({
    queryKey: ["/trucks", "all"],
    enabled,
    queryFn: ({ signal }) => fetchAll<TruckRef>("/trucks", {}, signal),
    staleTime: 60_000,
  });
}
