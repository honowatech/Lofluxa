/**
 * Doublures MSW (mode `full` et tests) de la panne à quatre options et de la remise en service (lot V4), aux
 * formes du back-end (types générés) :
 *   GET  /events/breakdown-options?trip_id=&occurred_at=&lat=&lon=&repair_delay_min=   BreakdownOptionsOut
 *   POST /events/truck-breakdown  (avec `option`)        EventResultOut ; sans `option`, la requête continue
 *                                                        vers les doublures existantes (L10)
 *   POST /trucks/{id}/repaired    {occurred_at?}         TruckRepairedOut (RP-06)
 * Les tournées sont celles du plan d'exemple du Journal (`samplePlan`) ; les camions candidats, ceux du jeu
 * commun (`src/mocks/db.ts`), pour que la correspondance de compartiments (RP-02) lise leurs vrais compartiments.
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import { todayLocal } from "@/lib/format";
import type {
  AffectedStopOut,
  BreakdownCandidateOut,
  BreakdownOption,
  BreakdownOptionOut,
  BreakdownOptionsOut,
  IsoDate,
  LocationOut,
  OnBoardItemOut,
  Schema,
  TruckRepairedOut,
} from "@/lib/types";
import { db } from "@/mocks/db";
import {
  API,
  authenticate,
  authorize,
  errorResponse,
  notFound,
  readJson,
  validation,
} from "@/mocks/handlers/helpers";

import type { EventResultOut, PlanOut, TripOut } from "./api";
import { samplePlan } from "./mocks";

const MINUTE = 60_000;

type RuleIssue = Schema<"RuleIssueOut">;

/** Libellés et devenir du produit à bord par option (`app/events/breakdown.py`). */
const LABELS: Record<BreakdownOption, string> = {
  reload_at_depot: "Rechargement au dépôt",
  transfer_on_site: "Transbordement sur place",
  repair_on_site: "Dépannage sur place",
  loss: "Perte",
};
const RULE_CODES: Record<BreakdownOption, string> = {
  reload_at_depot: "RP-01",
  transfer_on_site: "RP-02",
  repair_on_site: "RP-03",
  loss: "RP-04",
};
const FATES: Record<BreakdownOption, string> = {
  reload_at_depot: "reste en transit sur le camion en panne jusqu'à son issue (RS-12)",
  transfer_on_site: "transbordé sur le camion de remplacement",
  repair_on_site: "reste à bord et sera livré",
  loss: "déclaré perdu",
};

export interface BreakdownMockState {
  day: IsoDate;
  plan: PlanOut;
  /** Requêtes reçues (options lues, déclarations, remises en service). */
  optionQueries: Record<string, string | null>[];
  declarations: Record<string, unknown>[];
  repairs: { truck_id: string; body: Record<string, unknown> }[];
  /** Options rendues indisponibles par le test (motif). */
  unavailable: Partial<Record<BreakdownOption, string>>;
}

const shift = (iso: string | null | undefined, minutes: number) =>
  iso ? new Date(Date.parse(iso) + minutes * MINUTE).toISOString() : null;

function candidates(option: BreakdownOption): BreakdownCandidateOut[] {
  const truck = (plate: string) => db.trucks.find((t) => t.plate === plate);
  const big = truck("LT 519 CD");
  const medium = truck("LT 266 JK");
  const broken = truck("LT 357 NP");
  const candidate = (
    t: (typeof db.trucks)[number],
    driver: string | null,
    reasons: BreakdownCandidateOut["reasons"] = [],
  ): BreakdownCandidateOut => ({
    truck_id: t.id,
    plate: t.plate,
    size: t.size,
    total_capacity_l: t.total_capacity_l,
    assigned_driver_name: driver,
    other_trip_seqs: [],
    eligible: reasons.length === 0,
    reasons,
    suggested_driver_name: driver,
    driver_required: false,
    arrival_at: null,
    busy_until: null,
    // Correspondance proposée par le serveur : laissée vide ici (l'écran calcule la sienne).
    compartment_map: {},
    transferable_l: option === "transfer_on_site" ? t.total_capacity_l : 0,
  });
  const list: BreakdownCandidateOut[] = [];
  if (big) list.push(candidate(big, "Samuel Eto Nkoulou"));
  if (medium) list.push(candidate(medium, "Pierre Ngando"));
  if (broken)
    list.push(
      candidate(broken, null, [
        { rule_code: "RM-04", message: "Camion en panne jusqu'à sa remise en service (RP-06)." },
      ]),
    );
  return list;
}

/** Produit à bord de la tournée : volumes des arrêts non livrés, un compartiment par produit. */
function onBoardOf(trip: TripOut): {
  compartment_id: string;
  position: number;
  product_id: string;
  product_code: string;
  volume_l: number;
}[] {
  if (!["loaded", "in_progress"].includes(trip.status)) return [];
  const byProduct = new Map<string, { product_id: string; volume_l: number }>();
  for (const stop of trip.stops.filter((s) => s.status === "pending")) {
    for (const line of stop.deliveries ?? []) {
      const code = line.product_code ?? "?";
      const entry = byProduct.get(code) ?? { product_id: line.product_id, volume_l: 0 };
      entry.volume_l += line.planned_l;
      byProduct.set(code, entry);
    }
  }
  return [...byProduct.entries()].map(([product_code, entry], index) => ({
    compartment_id: `${trip.id}-c${index + 1}`,
    position: index + 1,
    product_id: entry.product_id,
    product_code,
    volume_l: entry.volume_l,
  }));
}

/** Résumé de la tournée en tête de l'assistant (`TripBriefOut`). */
function tripBrief(state: BreakdownMockState, trip: TripOut): BreakdownOptionsOut["trip"] {
  const count = (status: string) => trip.stops.filter((stop) => stop.status === status).length;
  const pending = trip.stops.filter((stop) => stop.status === "pending");
  return {
    trip_id: trip.id,
    source_trip_id: trip.id,
    plan_id: state.plan.id,
    plan_version: state.plan.version,
    plan_status: state.plan.status,
    seq: trip.seq,
    status: trip.status,
    truck_id: trip.truck_id,
    truck_plate: trip.truck_plate ?? null,
    driver_id: trip.driver_id ?? null,
    driver_name: trip.driver_name ?? null,
    depot_id: trip.depot_id,
    depot_code: trip.depot_code ?? null,
    pending_stops: pending.length,
    delivered_stops: count("delivered"),
    skipped_stops: count("skipped"),
    pending_l: pending.reduce((sum, stop) => sum + stop.planned_l, 0),
    pending_station_codes: pending.map((stop) => stop.station_code ?? "?"),
    can_replace_truck: true,
    can_replace_driver: true,
    blocked_reason: null,
  };
}

export function breakdownOptions(
  state: BreakdownMockState,
  trip: TripOut,
  query: Record<string, string | null>,
): BreakdownOptionsOut {
  const pending = trip.stops.filter((stop) => stop.status === "pending");
  const loaded = onBoardOf(trip);
  const totalOnBoard = loaded.reduce((sum, line) => sum + line.volume_l, 0);
  const plate = trip.truck_plate ?? "?";
  const repairDelay = Number(query.repair_delay_min ?? 120);
  const lat = query.lat ? Number(query.lat) : null;
  const lon = query.lon ? Number(query.lon) : null;
  const stops = (delayMin: number | null): AffectedStopOut[] =>
    pending.map((stop) => ({
      stop_id: stop.id,
      seq: stop.seq,
      station_id: stop.station_id,
      station_code: stop.station_code ?? null,
      planned_l: stop.planned_l,
      planned_arrival_at: stop.planned_arrival_at ?? null,
      simulated_arrival_at: delayMin === null ? null : shift(stop.planned_arrival_at, delayMin),
    }));
  const onBoard = (value: BreakdownOption | null): OnBoardItemOut[] =>
    loaded.map((line) => ({
      truck_id: trip.truck_id,
      truck_plate: trip.truck_plate ?? null,
      compartment_id: line.compartment_id,
      compartment_position: line.position,
      product_id: line.product_id,
      product_code: line.product_code,
      origin_depot_id: trip.depot_id,
      volume_l: line.volume_l,
      since: trip.actual_depart_at ?? trip.planned_depart_at ?? null,
      trip_id: trip.id,
      unsettled: false,
      fate: value ? FATES[value] : null,
    }));
  const lastStop = pending[pending.length - 1];
  const late = (minutes: number, severity: RuleIssue["severity"]): RuleIssue[] =>
    lastStop
      ? [
          {
            rule_code: "RM-10",
            severity,
            message: `${lastStop.station_name ?? "Station"} : arrivée ${minutes} min après la fermeture.`,
            trip_id: trip.id,
            trip_seq: trip.seq,
          },
        ]
      : [];
  const volume = new Intl.NumberFormat("fr-FR").format(totalOnBoard);
  const noProduct =
    loaded.length === 0 ? "Aucun produit à bord : la tournée n'est pas encore chargée." : null;

  const option = (
    value: BreakdownOption,
    patch: Omit<BreakdownOptionOut, "option" | "rule_code" | "label" | "available" | "reason_unavailable"> & {
      reason?: string | null;
    },
  ): BreakdownOptionOut => {
    const reason = state.unavailable[value] ?? patch.reason ?? null;
    const { reason: _ignored, ...rest } = patch;
    return {
      option: value,
      rule_code: RULE_CODES[value],
      label: LABELS[value],
      available: reason === null,
      reason_unavailable: reason,
      ...rest,
    };
  };

  const location: LocationOut =
    lat !== null && lon !== null
      ? { lat, lon, source: "gps", label: "coordonnées GPS saisies" }
      : {
          lat: 4.0469,
          lon: 9.7058,
          source: "estimated",
          label:
            pending.length > 0
              ? `position estimée entre le dépôt et ${pending[0].station_name ?? "le prochain arrêt"}`
              : "position estimée",
        };

  return {
    trip: tripBrief(state, trip),
    occurred_at: query.occurred_at ?? new Date().toISOString(),
    location,
    on_board: onBoard(null),
    options: [
      option("reload_at_depot", {
        replacement_truck_candidates: candidates("reload_at_depot"),
        affected_stops: stops(95),
        on_board: onBoard("reload_at_depot"),
        violations: late(10, "warning"),
        summary:
          `${pending.length} arrêt(s) passent sur une tournée de remplacement qui recharge au dépôt (RM-19). ${
            totalOnBoard > 0
              ? `Les ${volume} L à bord restent en transit sur ${plate} jusqu'à leur issue (RS-12).`
              : ""
          }`.trim(),
      }),
      option("transfer_on_site", {
        reason: noProduct,
        replacement_truck_candidates: candidates("transfer_on_site"),
        affected_stops: stops(70),
        on_board: onBoard("transfer_on_site"),
        violations: [],
        summary: `Un camion de remplacement vient au lieu de la panne, reçoit les ${volume} L à bord (transbordement, 45 min) puis livre les ${pending.length} arrêt(s) restants sans passer au dépôt.`,
      }),
      option("repair_on_site", {
        replacement_truck_candidates: [],
        affected_stops: stops(repairDelay),
        on_board: onBoard("repair_on_site"),
        violations: late(repairDelay - 60, repairDelay > 150 ? "blocking" : "warning"),
        summary: `${plate} est réparé sur place (${repairDelay} min) ; la même tournée reprend, horaires décalés et recontrôlés (RM-10, RM-11).`,
      }),
      option("loss", {
        reason: noProduct,
        replacement_truck_candidates: [],
        affected_stops: stops(null),
        on_board: onBoard("loss"),
        violations: [],
        summary: `Les ${volume} L à bord sont déclarés perdus ; les ${pending.length} arrêt(s) non livrés repassent « confirmée » (reliquat à replanifier).`,
      }),
    ],
  };
}

export function createBreakdownMocks(day: IsoDate = todayLocal()) {
  const state: BreakdownMockState = {
    day,
    plan: samplePlan(day),
    optionQueries: [],
    declarations: [],
    repairs: [],
    unavailable: {},
  };
  const findTrip = (id: string | null) => state.plan.trips.find((trip) => trip.id === id) ?? null;

  const handlers: HttpHandler[] = [
    http.get(`${API}/events/breakdown-options`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const params = new URL(request.url).searchParams;
      const query = Object.fromEntries(
        ["trip_id", "occurred_at", "lat", "lon", "repair_delay_min"].map((key) => [key, params.get(key)]),
      );
      state.optionQueries.push(query);
      const trip = findTrip(query.trip_id);
      if (!trip) return notFound("Tournée");
      return HttpResponse.json(breakdownOptions(state, trip, query));
    }),

    http.post(`${API}/events/truck-breakdown`, async ({ request }) => {
      const body = await readJson(request.clone());
      // Déclaration sans option (assistant de réaffectation L13) : laissée aux doublures du Journal.
      if (!body.option) return undefined;
      const user = authorize(request, ["dispatcher"]);
      if (user instanceof Response) return user;
      state.declarations.push(body);
      const trip = findTrip(String(body.trip_id));
      if (!trip) return notFound("Tournée");
      const option = body.option as BreakdownOption;
      if (option === "loss" && !(typeof body.loss_reason === "string" && body.loss_reason.trim()))
        return validation([
          { field: "loss_reason", message: "Le motif de la perte est obligatoire (RP-04)." },
        ]);
      if (option === "reload_at_depot" && !body.replacement_truck_id)
        return validation([
          { field: "replacement_truck_id", message: "Choisissez le camion de remplacement." },
        ]);
      if (option === "transfer_on_site" && !body.transfer_truck_id)
        return validation([
          { field: "transfer_truck_id", message: "Choisissez le camion de transbordement." },
        ]);
      if (state.unavailable[option])
        return errorResponse(409, "breakdown_option_unavailable", state.unavailable[option] as string);
      const pending = trip.stops.filter((stop) => stop.status === "pending").map((stop) => stop.id);
      const plan = {
        ...state.plan,
        id: `${state.plan.id}-v${state.plan.version + 1}`,
        version: state.plan.version + 1,
        status: "published",
      } as PlanOut;
      const occurred = typeof body.occurred_at === "string" ? body.occurred_at : new Date().toISOString();
      const labels: Record<BreakdownOption, string> = {
        reload_at_depot: "rechargement au dépôt (RP-01)",
        transfer_on_site: "transbordement sur place (RP-02)",
        repair_on_site: "dépannage sur place (RP-03)",
        loss: "perte (RP-04)",
      };
      const result: EventResultOut = {
        plan_id: plan.id,
        plan_version: plan.version,
        plan_status: "published",
        published: true,
        version_created: true,
        previous_plan_id: state.plan.id,
        previous_plan_version: state.plan.version,
        previous_plan_status: "archived",
        blocking_count: 0,
        warning_count: 0,
        violations: [],
        plan,
        event: {
          id: `event-breakdown-${state.declarations.length}`,
          day: state.day,
          type: "truck_breakdown",
          type_label: "Panne de camion",
          summary: `Panne de ${trip.truck_plate ?? "camion"} (tournée ${trip.seq}) : ${labels[option]}.`,
          occurred_at: occurred,
          created_at: new Date().toISOString(),
          actor_name: user.full_name,
          trip_id: trip.id,
          trip_seq: trip.seq,
          truck_plate: trip.truck_plate ?? null,
          payload: { option },
        },
        source_trip_id: trip.id,
        new_trip_id: option === "reload_at_depot" || option === "transfer_on_site" ? `${trip.id}-r` : null,
        trip_id: trip.id,
        truck_id: trip.truck_id,
        transferred_stop_ids: option === "repair_on_site" || option === "loss" ? [] : pending,
        kept_stop_ids: option === "repair_on_site" ? pending : [],
        other_impacted_trips: [],
        option,
        on_board: [],
        movement_ids: [],
        released_order_ids: [],
      };
      return HttpResponse.json(result);
    }),

    http.post(`${API}/trucks/:id/repaired`, async ({ request, params }) => {
      const user = authorize(request, ["dispatcher"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      const truck = db.trucks.find((t) => t.id === params.id);
      if (!truck) return notFound("Camion");
      if (truck.status !== "broken")
        return errorResponse(409, "truck_not_broken", "Ce camion n'est pas déclaré en panne.");
      state.repairs.push({ truck_id: truck.id, body });
      truck.status = "available";
      const repairedAt = typeof body.occurred_at === "string" ? body.occurred_at : new Date().toISOString();
      const out: TruckRepairedOut = {
        event: {
          id: `event-repaired-${state.repairs.length}`,
          day: state.day,
          type: "truck_repaired",
          type_label: "Remise en service d'un camion",
          summary: `${truck.plate} remis en service.`,
          occurred_at: repairedAt,
          created_at: new Date().toISOString(),
          actor_name: user.full_name,
          truck_plate: truck.plate,
          payload: {},
        },
        truck_id: truck.id,
        truck_plate: truck.plate,
        repaired_at: repairedAt,
        broken_since: null,
        period_closed: true,
      };
      return HttpResponse.json(out);
    }),
  ];
  return { state, handlers };
}
