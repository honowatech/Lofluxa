/**
 * Types de l'addendum V2 (stock, pannes à quatre options, multi-jours) : alias des schémas générés depuis
 * l'OpenAPI réelle (`api.gen.ts`, `./scripts/gen_api_types.sh`). Après une évolution de l'API, régénérer
 * suffit : un écart apparaît à la compilation.
 */
import type { IsoDateTime, UUID } from "./common";
import { allOf, type Schema } from "./schemas";

/* ------------------------------------------------------------------ énumérations (app/core/enums.py) */

const all = allOf;

export type StockMovementKind = Schema<"StockMovementKind">;
export const STOCK_MOVEMENT_KINDS = all<StockMovementKind>()([
  "count",
  "receipt",
  "loading",
  "delivery",
  "return",
  "transfer",
  "loss",
  "adjustment",
]);

export type StockMovementStatus = Schema<"StockMovementStatus">;
export const STOCK_MOVEMENT_STATUSES = all<StockMovementStatus>()(["planned", "done", "cancelled"]);

export type BreakdownOption = Schema<"BreakdownOption">;
export const BREAKDOWN_OPTIONS = all<BreakdownOption>()([
  "reload_at_depot",
  "transfer_on_site",
  "repair_on_site",
  "loss",
]);

export type OnBoardOutcome = Schema<"OnBoardOutcome">;
export const ON_BOARD_OUTCOMES = all<OnBoardOutcome>()(["return", "transfer", "loss", "keep"]);

export type UnavailabilityKind = Schema<"UnavailabilityKind">;

/**
 * Codes des alertes de stock du tableau de bord (`DashboardAlertOut.code`, `source = "stock"`). L'OpenAPI
 * type `code` en chaîne libre : la liste suit `app/stock/service.py` et `app/events/onboard.py`.
 */
export const V2_ALERT_CODES = ["on_board_unsettled", "stock_variance", "receipt_overdue"] as const;
export type V2AlertCode = (typeof V2_ALERT_CODES)[number];

/* ------------------------------------------------------------------ stock */

/** `GET /stock/depots?at=` → `Page[StockDepotOut]`. `movable_l` nul : aucun inventaire connu. */
export type StockDepotOut = Schema<"StockDepotOut">;
/** `GET /stock/movements` → `Page[StockMovementOut]`. */
export type StockMovementOut = Schema<"StockMovementOut">;

/** Filtres de `GET /stock/movements` (paramètres de requête). */
export interface StockMovementFilters {
  depot_id?: UUID;
  product_id?: UUID;
  truck_id?: UUID;
  kind?: StockMovementKind;
  /** Bornes ISO 8601 (UTC), incluses. */
  from?: IsoDateTime;
  to?: IsoDateTime;
}

export type StockCountIn = Schema<"StockCountIn">;
export type StockCountOut = Schema<"StockCountOut">;
export type StockReceiptIn = Schema<"StockReceiptIn">;
export type StockReceiptConfirmIn = Schema<"StockReceiptConfirmIn">;
export type StockCancelIn = Schema<"StockCancelIn">;
/** `GET /stock/on-board` → `Page[OnBoardOut]`. */
export type OnBoardOut = Schema<"OnBoardOut">;

/* ------------------------------------------------------------------ pannes et produit à bord */

export type OnBoardSettleIn = Schema<"OnBoardSettleIn">;
export type OnBoardSettleOut = Schema<"OnBoardSettleOut">;
/** Produit à bord d'un compartiment et son devenir (`fate` : phrase), dans une option ou une réponse. */
export type OnBoardItemOut = Schema<"OnBoardItemOut">;
/** Lieu de la panne (RP-05) : `source` = `gps` (saisi), `estimated` (entre deux arrêts) ou `depot`. */
export type LocationOut = Schema<"LocationOut">;
export type BreakdownCandidateOut = Schema<"BreakdownCandidateOut">;
export type AffectedStopOut = Schema<"AffectedStopOut">;
export type BreakdownOptionOut = Schema<"BreakdownOptionOut">;
/** `GET /events/breakdown-options` → la tournée, le lieu, le produit à bord et les quatre options. */
export type BreakdownOptionsOut = Schema<"BreakdownOptionsOut">;
/**
 * `POST /events/truck-breakdown` avec `option` (addendum V2). Nommé `…V2In` : `features/events/api.ts`
 * exporte déjà un `TruckBreakdownIn` réduit aux champs de l'assistant de réaffectation (RP-01).
 */
export type TruckBreakdownV2In = Schema<"TruckBreakdownIn">;
/** `POST /trucks/{id}/repaired`. */
export type TruckRepairedIn = Schema<"TruckRepairedIn">;
export type TruckRepairedOut = Schema<"TruckRepairedOut">;

/* ------------------------------------------------------------------ multi-jours */

export type PeriodResource = Schema<"PeriodOut">["resource"];
/** `GET /availability/periods` → `Page[PeriodOut]`. `ends_at` nul (`open`) : sans fin connue. */
export type AvailabilityPeriodOut = Schema<"PeriodOut">;

/** `GET /orders/to-replan?day=` → `Page[OrderToReplanOut]` (RJ-04). */
export type OrderToReplanOut = Schema<"OrderToReplanOut">;
export type OrdersReplanIn = Schema<"ReplanIn">;
export type OrdersReplanOut = Schema<"ReplanOut">;
