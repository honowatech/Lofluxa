/**
 * TYPES TEMPORAIRES — à remplacer par les types générés à l'intégration (`./scripts/gen_api_types.sh`).
 *
 * Écrits par le lot V6 (interface) d'après `docs/CONTRATS.md` §9.2, pendant que les lots V1 (stock), V4 (pannes)
 * et V5 (multi-jours) livrent les routes. Là où le contrat ne détaille pas une sous-structure, la forme retenue
 * est une hypothèse, signalée « (hypothèse V6) » et reprise dans `docs/questions/v6-interface.md`.
 * À l'intégration : régénérer `api.gen.ts`, remplacer chaque type ci-dessous par l'alias du schéma généré
 * (`Schema<"StockMovementOut">`…), puis `pnpm build` : les écarts apparaissent à la compilation.
 */
import type { IsoDate, IsoDateTime, UUID, Violation } from "./common";
import type { Schema } from "./schemas";

/* ------------------------------------------------------------------ énumérations (app/core/enums.py) */

export const STOCK_MOVEMENT_KINDS = [
  "count",
  "receipt",
  "loading",
  "delivery",
  "return",
  "transfer",
  "loss",
  "adjustment",
] as const;
export type StockMovementKind = (typeof STOCK_MOVEMENT_KINDS)[number];

export const STOCK_MOVEMENT_STATUSES = ["planned", "done", "cancelled"] as const;
export type StockMovementStatus = (typeof STOCK_MOVEMENT_STATUSES)[number];

export const BREAKDOWN_OPTIONS = ["reload_at_depot", "transfer_on_site", "repair_on_site", "loss"] as const;
export type BreakdownOption = (typeof BREAKDOWN_OPTIONS)[number];

export const ON_BOARD_OUTCOMES = ["return", "transfer", "loss", "keep"] as const;
export type OnBoardOutcome = (typeof ON_BOARD_OUTCOMES)[number];

/** Codes des alertes nouvelles du tableau de bord (`DashboardAlertOut.code`), CONTRATS §9.2. */
export const V2_ALERT_CODES = ["on_board_unsettled", "stock_variance", "receipt_overdue"] as const;
export type V2AlertCode = (typeof V2_ALERT_CODES)[number];

/** Nouveaux types d'événement du journal (`EventType`), absents des types générés avant l'intégration. */
export const V2_EVENT_TYPES = ["stock_count", "stock_receipt", "on_board_outcome", "truck_repaired"] as const;
export type V2EventType = (typeof V2_EVENT_TYPES)[number];

/* ------------------------------------------------------------------ stock (lot V1) */

/**
 * `GET /stock/depots?at=` → `Page[DepotStockOut]`. Nommé `StockDepotOut` ici : le nom `DepotStockOut` désigne
 * déjà la ligne de `GET /availability/depot-stocks` dans les types générés (collision à trancher, voir questions).
 */
export interface StockDepotOut {
  depot_id: UUID;
  depot_code: string;
  product_id: UUID;
  product_code: string;
  at: IsoDateTime;
  /** Déplaçable ; `null` = aucun inventaire connu (« stock non renseigné »). */
  movable_l: number | null;
  in_transit_l: number;
  /** Déplaçable + en transit ; `null` si le déplaçable est inconnu. */
  real_l: number | null;
  last_count_at: IsoDateTime | null;
  last_count_variance_l: number | null;
  /** Réceptions prévues (non confirmées) après `at` (RS-03). */
  planned_receipts_l: number;
}

/** `GET /stock/movements` → `Page[StockMovementOut]`. */
export interface StockMovementOut {
  id: UUID;
  kind: StockMovementKind;
  status: StockMovementStatus;
  occurred_at: IsoDateTime;
  created_at: IsoDateTime;
  product_code: string;
  volume_l: number;
  depot_code: string | null;
  truck_plate: string | null;
  compartment_position: number | null;
  to_truck_plate: string | null;
  station_code: string | null;
  trip_id: UUID | null;
  event_id: UUID | null;
  /** Mouvement annulé par celui-ci (`adjustment`, RS-05). */
  cancels_id: UUID | null;
  reason: string | null;
  /** Écart d'inventaire (`count`, RS-02). */
  variance_l: number | null;
  actor_name: string | null;
}

export interface StockMovementFilters {
  depot_id?: UUID;
  product_id?: UUID;
  truck_id?: UUID;
  kind?: StockMovementKind;
  /** Bornes ISO 8601 (UTC). */
  from?: IsoDateTime;
  to?: IsoDateTime;
}

export interface StockCountIn {
  depot_id: UUID;
  product_id: UUID;
  movable_l: number;
  occurred_at?: IsoDateTime;
}
export interface StockCountOut {
  movement_id: UUID;
  variance_l: number | null;
}

export interface StockReceiptIn {
  depot_id: UUID;
  product_id: UUID;
  volume_l: number;
  expected_at: IsoDateTime;
}
export interface StockReceiptConfirmIn {
  volume_l: number;
  occurred_at: IsoDateTime;
}
export interface StockCancelIn {
  reason: string;
}

/** `GET /stock/on-board` → `Page[OnBoardOut]`. */
export interface OnBoardOut {
  truck_id: UUID;
  truck_plate: string;
  compartment_id: UUID;
  compartment_position: number;
  product_code: string;
  origin_depot_code: string;
  volume_l: number;
  since: IsoDateTime;
  trip_id: UUID | null;
  /** Tournée terminée sans issue choisie (alerte RS-12). */
  unsettled: boolean;
}

/* ------------------------------------------------------------------ pannes et produit à bord (lot V4) */

/** `POST /trucks/{id}/on-board/settle`. `to_compartments` : compartiment d'origine → compartiment d'arrivée. */
export interface OnBoardSettleIn {
  outcome: OnBoardOutcome;
  compartment_ids?: UUID[];
  depot_id?: UUID;
  to_truck_id?: UUID;
  to_compartments?: Record<UUID, UUID>;
  reason?: string;
  occurred_at?: IsoDateTime;
}
/** Réponse : « mouvements créés + événement `on_board_outcome` » (hypothèse V6 sur les noms de champs). */
export interface OnBoardSettleOut {
  movement_ids: UUID[];
  event_id: UUID | null;
}

/** Lieu de la panne (RP-05) : saisi, ou estimé par le serveur entre deux arrêts (hypothèse V6). */
export interface BreakdownLocationOut {
  lat: number;
  lon: number;
  estimated: boolean;
  /** Repère lisible, ex. « entre OLA Bonanjo et OLA Deido ». */
  label?: string | null;
}

/** Camion candidat d'une option (hypothèse V6 : mêmes motifs `{rule_code, message}` que `ReasonOut`). */
export interface BreakdownCandidateOut {
  truck_id: UUID;
  plate: string;
  eligible: boolean;
  reasons: { rule_code: string | null; message: string }[];
  driver_name?: string | null;
  /** Heure d'arrivée estimée au lieu de la panne (RP-02) ou au dépôt (RP-01). */
  eta_at?: IsoDateTime | null;
  /** Compartiments compatibles avec le produit à bord (RP-02). */
  compatible_compartments?: number | null;
}

/** Arrêt touché par une option (hypothèse V6). */
export interface BreakdownStopOut {
  stop_id: UUID;
  seq: number;
  station_code: string | null;
  station_name: string | null;
  product_code?: string | null;
  planned_l: number;
  planned_arrival_at: IsoDateTime | null;
  /** Nouvelle heure d'arrivée (RP-02, RP-03) ; `null` si l'arrêt n'est plus servi par cette tournée. */
  new_arrival_at?: IsoDateTime | null;
  /** Devenir de l'arrêt : servi par le remplaçant, repris par la même tournée, ou rendu au reliquat. */
  outcome?: "replacement" | "same_trip" | "remainder" | null;
}

/** Produit à bord et son devenir dans l'option (hypothèse V6). */
export interface BreakdownOnBoardOut {
  compartment_id: UUID;
  compartment_position: number;
  product_code: string;
  volume_l: number;
  /** `stays` : reste en transit (RS-12) ; `transferred` ; `delivered` ; `lost`. */
  fate: "stays" | "transferred" | "delivered" | "lost";
}

export interface BreakdownOptionOut {
  option: BreakdownOption;
  available: boolean;
  reason_unavailable: string | null;
  replacement_truck_candidates: BreakdownCandidateOut[];
  affected_stops: BreakdownStopOut[];
  on_board: BreakdownOnBoardOut[];
  violations: Violation[];
  summary: string;
}

/**
 * `GET /events/breakdown-options` → « les quatre options ». Enveloppe retenue (hypothèse V6) ; un tableau nu
 * d'options est aussi accepté (`normalizeBreakdownOptions`).
 */
export interface BreakdownOptionsOut {
  trip_id: UUID;
  occurred_at: IsoDateTime | null;
  location: BreakdownLocationOut | null;
  options: BreakdownOptionOut[];
}

/** `POST /events/truck-breakdown` (existant) + champs V2. */
export interface TruckBreakdownV2In {
  trip_id: UUID;
  option: BreakdownOption;
  occurred_at?: IsoDateTime;
  reason?: string;
  location?: { lat: number; lon: number };
  /** RP-01 (champ existant). */
  replacement_truck_id?: UUID;
  /** RP-03. */
  repair_delay_min?: number;
  /** RP-02. */
  transfer_truck_id?: UUID;
  compartment_map?: Record<UUID, UUID>;
  /** RP-04. */
  loss_reason?: string;
}

/** `POST /trucks/{id}/repaired`. */
export interface TruckRepairedIn {
  occurred_at: IsoDateTime;
}

/* ------------------------------------------------------------------ multi-jours (lot V5) */

export type PeriodResource = "truck" | "driver";

/** `GET /availability/periods` (hypothèse V6 sur les champs : le contrat ne les détaille pas). */
export interface AvailabilityPeriodOut {
  id: UUID;
  resource: PeriodResource;
  resource_id: UUID;
  /** Immatriculation ou nom du chauffeur. */
  resource_label: string;
  start_at: IsoDateTime;
  /** `null` : fin ouverte (ex. panne jusqu'à remise en service, RP-06). */
  end_at: IsoDateTime | null;
  reason: string | null;
  event_id: UUID | null;
}

/** `GET /orders/to-replan?day=` → `Page[OrderOut]` + champs RJ-04. */
export type OrderToReplanOut = Schema<"OrderOut"> & {
  origin_day: IsoDate;
  age_days: number;
  reason: string | null;
};

export interface OrdersReplanIn {
  order_ids: UUID[];
  day: IsoDate;
}
