/**
 * Doublures MSW des routes multi-jours (CONTRATS §9.2, lot V5) consommées par la Journée, d'après le contrat :
 *   GET  /availability/periods?resource=&id=&from=&to=   indisponibilités avec début et fin ouverte (RJ-02)
 *   GET  /orders/to-replan?day=                          commandes à replanifier (RJ-04)
 *   POST /orders/replan {order_ids, day}                 reconfirmation en lot
 * et les alertes nouvelles du tableau de bord (`mockV2Alerts`, RS-02 / RS-03 / RS-12).
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import { addDays, dayBoundsUtc, todayLocal } from "@/lib/format";
import type { AvailabilityPeriodOut, IsoDate, OrderToReplanOut, Schema } from "@/lib/types";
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
  return [
    {
      id: "period-broken",
      resource: "truck",
      resource_id: broken.id,
      resource_label: broken.plate,
      start_at: start(addDays(today, -2), "10:40"),
      end_at: null,
      reason: "Panne : boîte de vitesses",
      event_id: "event-breakdown-357",
    },
    {
      id: "period-maintenance",
      resource: "truck",
      resource_id: maintenance.id,
      resource_label: maintenance.plate,
      start_at: start(addDays(today, -1), "06:00"),
      end_at: start(addDays(today, 2), "18:00"),
      reason: "Maintenance programmée",
      event_id: null,
    },
    {
      id: "period-leave",
      resource: "driver",
      resource_id: onLeave.id,
      resource_label: onLeave.full_name,
      start_at: start(today, "00:00"),
      end_at: start(addDays(today, 5), "00:00"),
      reason: "Congé annuel",
      event_id: null,
    },
  ];
}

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
    reason: string,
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
    };
  };
  return [
    order(1, 3, "GASOIL", 12000, 4200, 1, "Reliquat non livré (livraison partielle)", "urgent"),
    order(2, 6, "SUPER", 9000, 9000, 1, "Arrêt sauté : station fermée"),
    order(3, 10, "GASOIL", 15000, 15000, 3, "Reportée (pénurie produit)"),
  ];
}

/** Alertes nouvelles du tableau de bord, dans la forme `DashboardAlertOut` (hypothèse V6 sur la charge utile). */
export function mockV2Alerts(stock: StockMocks | null, source: Db = db): DashboardAlert[] {
  const now = Date.now();
  const base = {
    plan_id: null,
    trip_id: null,
    trip_seq: null,
    event_id: null,
    event_type: null,
  } satisfies Partial<DashboardAlert>;
  const alerts: DashboardAlert[] = [];
  for (const truck of stock ? unsettledTrucks(stock.state(), source) : []) {
    alerts.push({
      ...base,
      source: "stock",
      severity: "warning",
      code: "on_board_unsettled",
      message: `${truck.plate} : ${new Intl.NumberFormat("fr-FR").format(truck.volume_l)} L à bord après la fin de tournée, aucune issue choisie.`,
      occurred_at: new Date(now - 2 * HOUR).toISOString(),
      payload: { truck_id: truck.truck_id },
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
      payload: null,
    },
    {
      ...base,
      source: "stock",
      severity: "warning",
      code: "receipt_overdue",
      message: "Réception SCDP-DLA super de 45 000 L prévue il y a 4 h, non confirmée.",
      occurred_at: new Date(now - 4 * HOUR).toISOString(),
      payload: null,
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
      const rows = state().periods.filter(
        (period) =>
          (!resource || period.resource === resource) &&
          (!id || period.resource_id === id) &&
          (!to || Date.parse(period.start_at) < Date.parse(to)) &&
          (!from || period.end_at === null || Date.parse(period.end_at) > Date.parse(from)),
      );
      return HttpResponse.json({ items: rows, total: rows.length, limit: 500, offset: 0 });
    }),

    http.get(`${API}/orders/to-replan`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const day = new URL(request.url).searchParams.get("day") ?? todayLocal();
      // Une commande d'origine postérieure au jour consulté n'est pas encore « à replanifier ».
      const rows = state().toReplan.filter((order) => order.origin_day < day);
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
      const items = moved.map(({ origin_day: _o, age_days: _a, reason: _r, ...order }) => ({
        ...order,
        day,
      }));
      return HttpResponse.json({ items, total: items.length, limit: 500, offset: 0 });
    }),
  ];
  return { state, handlers };
}
