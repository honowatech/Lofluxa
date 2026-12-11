/**
 * Doublures MSW (mode `full` et tests) des routes multi-jours consommées par la Journée, aux formes du back-end :
 *   GET  /availability/periods?resource=&id=&from=&to=   Page[PeriodOut] (RJ-02 ; `from`, `to` : jours locaux)
 *   GET  /orders/to-replan?day=                          Page[OrderToReplanOut] (RJ-04)
 *   POST /orders/replan {order_ids, day}                 ReplanOut (résultat par commande)
 * et les alertes de stock du tableau de bord (`mockV2Alerts`, RS-02 / RS-03 / RS-12).
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import { addDays, dayBoundsUtc, todayLocal } from "@/lib/format";
import type {
  AvailabilityPeriodOut,
  IsoDate,
  OrdersReplanOut,
  OrderToReplanOut,
  Schema,
  UnavailabilityKind,
} from "@/lib/types";
import { db, type Db } from "@/mocks/db";
import { API, authenticate, authorize, readJson, validation } from "@/mocks/handlers/helpers";

import type { StockMocks } from "../stock/mocks";
import { unsettledTrucks } from "../stock/mocks";

type DashboardAlert = Schema<"DashboardAlertOut">;

const HOUR = 3_600_000;

/** Indisponibilités : panne ouverte (RP-06), maintenance bornée, congé d'un chauffeur. */
export function seedPeriods(source: Db, today: IsoDate = todayLocal()): AvailabilityPeriodOut[] {
  const truck = (plate: string) => source.trucks.find((t) => t.plate === plate) as Db["trucks"][number];
  const broken = truck("LT 357 NP");
  const maintenance = truck("LT 733 EF");
  const onLeave = source.drivers.find((d) => d.status === "leave") ?? source.drivers[5];
  const start = (day: IsoDate, hm = "08:00") =>
    new Date(
      Date.parse(dayBoundsUtc(day).from) + (Number(hm.slice(0, 2)) * 60 + Number(hm.slice(3))) * 60_000,
    ).toISOString();
  const KIND_LABELS: Record<UnavailabilityKind, string> = {
    breakdown: "Panne",
    maintenance: "Maintenance",
    leave: "Congé",
    other: "Indisponible",
  };
  const period = (
    id: string,
    resource: "truck" | "driver",
    resourceId: string,
    label: string,
    kind: UnavailabilityKind,
    startsAt: string,
    endsAt: string | null,
    reason: string | null,
    eventId: string | null,
  ): AvailabilityPeriodOut => ({
    id,
    resource,
    resource_id: resourceId,
    truck_id: resource === "truck" ? resourceId : null,
    driver_id: resource === "driver" ? resourceId : null,
    label,
    kind,
    kind_label: KIND_LABELS[kind],
    reason,
    starts_at: startsAt,
    ends_at: endsAt,
    open: endsAt === null,
    event_id: eventId,
    created_at: startsAt,
    created_by: null,
  });
  return [
    period(
      "period-broken",
      "truck",
      broken.id,
      broken.plate,
      "breakdown",
      start(addDays(today, -2), "10:40"),
      null,
      "Panne : boîte de vitesses",
      "event-breakdown-357",
    ),
    period(
      "period-maintenance",
      "truck",
      maintenance.id,
      maintenance.plate,
      "maintenance",
      start(addDays(today, -1), "06:00"),
      start(addDays(today, 2), "18:00"),
      "Maintenance programmée",
      null,
    ),
    period(
      "period-leave",
      "driver",
      onLeave.id,
      onLeave.full_name,
      "leave",
      start(today, "00:00"),
      start(addDays(today, 5), "00:00"),
      "Congé annuel",
      null,
    ),
  ];
}

/** Libellés de `OrderToReplanOut.reason` (le serveur envoie `reason_label`). */
const REPLAN_REASON_LABELS: Record<OrderToReplanOut["reason"], string> = {
  not_served: "Non servie",
  postponed: "Reportée",
  remainder: "Reliquat non livré",
};

/** Commandes restées à servir (RJ-04) : reliquat, report, non servie ; une urgente garde sa priorité. */
export function seedToReplan(source: Db, today: IsoDate = todayLocal()): OrderToReplanOut[] {
  const product = (code: string) => source.products.find((p) => p.code === code) as Db["products"][number];
  const order = (
    index: number,
    stationIndex: number,
    productCode: string,
    requested: number,
    remaining: number,
    ageDays: number,
    reason: OrderToReplanOut["reason"],
    priority: OrderToReplanOut["priority"] = "normal",
  ): OrderToReplanOut => {
    const station = source.stations[stationIndex];
    const p = product(productCode);
    const origin = addDays(today, -ageDays);
    return {
      id: `replan-${index}`,
      day: origin,
      station_id: station.id,
      station_code: station.code,
      station_name: station.name,
      product_id: p.id,
      product_code: p.code,
      product_label: p.label,
      requested_l: requested,
      priority,
      window_start: null,
      window_end: null,
      comment: null,
      status: "confirmed",
      source: "manual",
      import_batch_id: null,
      created_at: new Date(Date.parse(dayBoundsUtc(origin).from) + 6 * HOUR).toISOString(),
      updated_at: new Date(Date.parse(dayBoundsUtc(origin).from) + 15 * HOUR).toISOString(),
      is_reference: false,
      planned_l: requested,
      delivered_l: requested - remaining,
      remaining_l: remaining,
      warnings: [],
      origin_day: origin,
      age_days: ageDays,
      reason,
      reason_label: REPLAN_REASON_LABELS[reason],
    };
  };
  return [
    order(1, 3, "GASOIL", 12000, 4200, 1, "remainder", "urgent"),
    order(2, 6, "SUPER", 9000, 9000, 1, "not_served"),
    order(3, 10, "GASOIL", 15000, 15000, 3, "postponed"),
  ];
}

/**
 * Alertes de stock du tableau de bord, dans la forme `DashboardAlertOut` et avec les charges utiles du back-end
 * (`app/events/onboard.py`, `app/stock/service.py`).
 */
export function mockV2Alerts(stock: StockMocks | null, source: Db = db): DashboardAlert[] {
  const now = Date.now();
  const base = {
    plan_id: null,
    trip_id: null,
    trip_seq: null,
    event_id: null,
    event_type: null,
  } satisfies Partial<DashboardAlert>;
  const depotId = (code: string) => source.depots.find((d) => d.code === code)?.id ?? null;
  const productId = (code: string) => source.products.find((p) => p.code === code)?.id ?? null;
  const alerts: DashboardAlert[] = [];
  for (const truck of stock ? unsettledTrucks(stock.state(), source) : []) {
    alerts.push({
      ...base,
      source: "stock",
      severity: "warning",
      code: "on_board_unsettled",
      message: `${truck.plate} : ${new Intl.NumberFormat("fr-FR").format(truck.volume_l)} L à bord après la fin de tournée, aucune issue choisie.`,
      occurred_at: new Date(now - 2 * HOUR).toISOString(),
      payload: { truck_id: truck.truck_id, truck_plate: truck.plate, volume_l: truck.volume_l, lines: [] },
    });
  }
  alerts.push(
    {
      ...base,
      source: "stock",
      severity: "warning",
      code: "stock_variance",
      message: "Inventaire SCDP-DLA gasoil : écart de −350 L avec le déplaçable calculé.",
      occurred_at: new Date(now - 6 * HOUR).toISOString(),
      payload: {
        movement_id: "mock-count-variance",
        depot_id: depotId("SCDP-DLA"),
        product_id: productId("GASOIL"),
        movable_l: 41_650,
        computed_l: 42_000,
        variance_l: -350,
        variance_pct: 0.83,
        threshold_pct: 0.5,
      },
    },
    {
      ...base,
      source: "stock",
      severity: "warning",
      code: "receipt_overdue",
      message: "Réception SCDP-DLA super de 45 000 L prévue il y a 4 h, non confirmée.",
      occurred_at: new Date(now - 4 * HOUR).toISOString(),
      payload: {
        movement_id: "mock-receipt-overdue",
        depot_id: depotId("SCDP-DLA"),
        product_id: productId("SUPER"),
        volume_l: 45_000,
        expected_at: new Date(now - 4 * HOUR).toISOString(),
      },
    },
  );
  return alerts;
}

export interface DayV2State {
  periods: AvailabilityPeriodOut[];
  toReplan: OrderToReplanOut[];
  replanCalls: { order_ids: string[]; day: string }[];
}

export function createDayV2Mocks() {
  let builtFrom: Db | null = null;
  let current: DayV2State | null = null;
  const state = () => {
    if (builtFrom !== db || !current) {
      builtFrom = db;
      current = { periods: seedPeriods(db), toReplan: seedToReplan(db), replanCalls: [] };
    }
    return current;
  };

  const handlers: HttpHandler[] = [
    http.get(`${API}/availability/periods`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const params = new URL(request.url).searchParams;
      const resource = params.get("resource");
      const id = params.get("id");
      const from = params.get("from");
      const to = params.get("to");
      // `from`, `to` : jours locaux inclus (le serveur les convertit en bornes de journée).
      const start = from ? dayBoundsUtc(from).from : null;
      const end = to ? dayBoundsUtc(to).to : null;
      const rows = state().periods.filter(
        (period) =>
          (!resource || period.resource === resource) &&
          (!id || period.resource_id === id) &&
          (!end || Date.parse(period.starts_at) < Date.parse(end)) &&
          (!start || period.ends_at === null || Date.parse(period.ends_at) > Date.parse(start)),
      );
      return HttpResponse.json({ items: rows, total: rows.length, limit: 500, offset: 0 });
    }),

    http.get(`${API}/orders/to-replan`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const day = new URL(request.url).searchParams.get("day") ?? todayLocal();
      // Une commande d'origine postérieure au jour consulté n'est pas encore « à replanifier ».
      const rows = state().toReplan.filter((order) => (order.origin_day ?? order.day) < day);
      return HttpResponse.json({ items: rows, total: rows.length, limit: 500, offset: 0 });
    }),

    http.post(`${API}/orders/replan`, async ({ request }) => {
      const user = authorize(request, ["dispatcher"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      const ids = Array.isArray(body.order_ids) ? (body.order_ids as string[]) : [];
      const day = typeof body.day === "string" ? body.day : "";
      if (ids.length === 0) return validation([{ field: "order_ids", message: "Aucune commande choisie." }]);
      if (!day) return validation([{ field: "day", message: "Le jour est obligatoire." }]);
      const s = state();
      s.replanCalls.push({ order_ids: ids, day });
      const moved = s.toReplan.filter((order) => ids.includes(order.id));
      s.toReplan = s.toReplan.filter((order) => !ids.includes(order.id));
      const results = moved.map(({ age_days: _a, reason: _r, reason_label: _l, ...order }) => ({
        order_id: order.id,
        ok: true,
        order: { ...order, day, origin_day: order.origin_day ?? order.day },
        warnings: [],
        error: null,
      }));
      const out: OrdersReplanOut = { day, replanned: results.length, failed: 0, results };
      return HttpResponse.json(out);
    }),
  ];
  return { state, handlers };
}
