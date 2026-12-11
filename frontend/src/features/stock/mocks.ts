/**
 * Doublures MSW des routes « stock dans le temps » et « produit à bord » (lots V1 et V4), aux formes du back-end
 * (types générés) : servies en mode `full` (`screens.ts`) et dans les tests ; le mode `partial` va à la vraie API.
 *
 * Petit registre de mouvements cohérent avec les règles de l'addendum : déplaçable = dernier inventaire − chargements
 * + réceptions réalisées + retours depuis cet inventaire (RS-01, RS-03) ; écart d'inventaire (RS-02) ; projection
 * pour un instant futur (RS-07) ; annulation par mouvement `adjustment` (RS-05) ; produit à bord et issue (RS-10,
 * RS-11). Dépôts, produits et camions : ceux du jeu commun (`src/mocks/db.ts`), relus à chaque requête.
 *
 *   const mocks = createStockMocks();
 *   server.use(...mocks.handlers);
 *   mocks.state().received   // corps des écritures reçues
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import { todayLocal } from "@/lib/format";
import type {
  OnBoardOut,
  OnBoardSettleOut,
  StockDepotOut,
  StockMovementKind,
  StockMovementOut,
  StockMovementStatus,
} from "@/lib/types";
import { db, type Db } from "@/mocks/db";
import {
  API,
  authenticate,
  authorize,
  errorResponse,
  notFound,
  paginate,
  readJson,
  validation,
} from "@/mocks/handlers/helpers";

const HOUR = 3_600_000;

interface Movement {
  id: string;
  kind: StockMovementKind;
  status: StockMovementStatus;
  occurred_at: string;
  created_at: string;
  product_id: string;
  volume_l: number;
  depot_id: string | null;
  truck_id: string | null;
  compartment_id: string | null;
  to_truck_id: string | null;
  station_code: string | null;
  trip_id: string | null;
  event_id: string | null;
  cancels_id: string | null;
  reason: string | null;
  variance_l: number | null;
  /** Valeur saisie d'un inventaire. */
  count_l: number | null;
  actor_name: string | null;
}

interface Line {
  truck_id: string;
  compartment_id: string;
  product_id: string;
  origin_depot_id: string;
  volume_l: number;
  since: string;
  trip_id: string | null;
  unsettled: boolean;
}

/** Chargement prévu d'un plan publié, pas encore réalisé (projection RS-07). */
interface PlannedLoading {
  depot_id: string;
  product_id: string;
  at: string;
  volume_l: number;
}

export interface StockMockState {
  movements: Movement[];
  onBoard: Line[];
  plannedLoadings: PlannedLoading[];
  /** Écritures reçues : chemin et corps. */
  received: { path: string; body: Record<string, unknown> }[];
}

let sequence = 0;
const newId = (prefix: string) => {
  sequence += 1;
  return `${prefix}-${sequence.toString(16).padStart(6, "0")}`;
};

const minute = (ms: number) => new Date(Math.floor(ms / 60_000) * 60_000).toISOString();

const SUPPLY = "Hervé Mbah";
const DISPATCH = "Awa Dispatcher";

function refs(source: Db) {
  const depot = (code: string) => source.depots.find((d) => d.code === code) as Db["depots"][number];
  const product = (code: string) => source.products.find((p) => p.code === code) as Db["products"][number];
  const truck = (plate: string) => source.trucks.find((t) => t.plate === plate) as Db["trucks"][number];
  return { depot, product, truck };
}

/** Jeu initial : instants relatifs à `now` (aucun mouvement réalisé dans le futur). */
export function seedStock(source: Db, now = Date.now()): StockMockState {
  const { depot, product, truck } = refs(source);
  const dla = depot("SCDP-DLA").id;
  const bon = depot("DEP-BON").id;
  const superP = product("SUPER").id;
  const gasoil = product("GASOIL").id;
  const petrole = product("PETROLE").id;
  const t482 = truck("LT 482 AB");
  const t120 = truck("LT 120 GH");
  const at = (hoursAgo: number) => minute(now - hoursAgo * HOUR);

  const base = (patch: Partial<Movement> & Pick<Movement, "kind" | "product_id" | "volume_l">): Movement => ({
    id: newId("mv"),
    status: "done",
    occurred_at: at(1),
    created_at: at(1),
    depot_id: null,
    truck_id: null,
    compartment_id: null,
    to_truck_id: null,
    station_code: null,
    trip_id: null,
    event_id: null,
    cancels_id: null,
    reason: null,
    variance_l: null,
    count_l: null,
    actor_name: SUPPLY,
    ...patch,
  });
  const count = (
    depotId: string,
    productId: string,
    value: number,
    hoursAgo: number,
    variance: number | null,
  ) =>
    base({
      kind: "count",
      depot_id: depotId,
      product_id: productId,
      volume_l: value,
      count_l: value,
      variance_l: variance,
      occurred_at: at(hoursAgo),
      created_at: at(hoursAgo),
    });

  const movements: Movement[] = [
    count(dla, superP, 180000, 30, null),
    count(dla, gasoil, 240000, 30, null),
    count(dla, petrole, 40000, 30, null),
    count(bon, superP, 60000, 30, null),
    count(bon, gasoil, 90000, 30, null),
    // Deuxième inventaire du jour avec un écart (RS-02) : effet de température, fuite…
    count(dla, gasoil, 225650, 6, -350),
    base({
      kind: "loading",
      depot_id: dla,
      product_id: gasoil,
      volume_l: 18000,
      truck_id: t482.id,
      compartment_id: t482.compartments[0].id,
      occurred_at: at(5),
      created_at: at(5),
      actor_name: "Paul Fleet",
      trip_id: "trip-482-1",
    }),
    base({
      kind: "loading",
      depot_id: dla,
      product_id: superP,
      volume_l: 9000,
      truck_id: t482.id,
      compartment_id: t482.compartments[1].id,
      occurred_at: at(5),
      created_at: at(5),
      actor_name: "Paul Fleet",
      trip_id: "trip-482-1",
    }),
    base({
      kind: "delivery",
      product_id: gasoil,
      volume_l: 13800,
      truck_id: t482.id,
      compartment_id: t482.compartments[0].id,
      station_code: "DLA-004",
      occurred_at: at(3),
      created_at: at(3),
      actor_name: "Paul Fleet",
      trip_id: "trip-482-1",
    }),
    base({
      kind: "delivery",
      product_id: superP,
      volume_l: 6500,
      truck_id: t482.id,
      compartment_id: t482.compartments[1].id,
      station_code: "DLA-002",
      occurred_at: at(2.5),
      created_at: at(2.5),
      actor_name: "Paul Fleet",
      trip_id: "trip-482-1",
    }),
    base({
      kind: "loading",
      depot_id: bon,
      product_id: gasoil,
      volume_l: 7000,
      truck_id: t120.id,
      compartment_id: t120.compartments[0].id,
      occurred_at: at(26),
      created_at: at(26),
      actor_name: "Paul Fleet",
      trip_id: "trip-120-0",
    }),
    base({
      kind: "receipt",
      depot_id: bon,
      product_id: superP,
      volume_l: 30000,
      occurred_at: at(28),
      created_at: at(40),
    }),
    // Réception prévue, non confirmée et dépassée (alerte RS-03) ; puis une réception prévue demain.
    base({
      kind: "receipt",
      status: "planned",
      depot_id: dla,
      product_id: superP,
      volume_l: 45000,
      occurred_at: at(4),
      created_at: at(28),
    }),
    base({
      kind: "receipt",
      status: "planned",
      depot_id: dla,
      product_id: gasoil,
      volume_l: 60000,
      occurred_at: minute(now + 20 * HOUR),
      created_at: at(2),
    }),
    // Saisie erronée puis annulée (RS-05).
    base({
      kind: "loss",
      status: "cancelled",
      product_id: petrole,
      volume_l: 1200,
      truck_id: t120.id,
      compartment_id: t120.compartments[2].id,
      reason: "Fuite supposée au retour",
      occurred_at: at(20),
      created_at: at(20),
      actor_name: DISPATCH,
    }),
  ];
  const cancelled = movements[movements.length - 1];
  movements.push(
    base({
      kind: "adjustment",
      product_id: petrole,
      volume_l: 1200,
      cancels_id: cancelled.id,
      reason: "Aucune fuite : jaugeage erroné",
      occurred_at: at(19),
      created_at: at(19),
      actor_name: DISPATCH,
    }),
  );

  return {
    movements,
    onBoard: [
      // Tournée terminée avec reliquat : produit à bord non soldé (RS-10, alerte RS-12).
      {
        truck_id: t482.id,
        compartment_id: t482.compartments[0].id,
        product_id: gasoil,
        origin_depot_id: dla,
        volume_l: 4200,
        since: at(5),
        trip_id: "trip-482-1",
        unsettled: true,
      },
      {
        truck_id: t482.id,
        compartment_id: t482.compartments[1].id,
        product_id: superP,
        origin_depot_id: dla,
        volume_l: 2500,
        since: at(5),
        trip_id: "trip-482-1",
        unsettled: true,
      },
      // Produit gardé à bord la nuit (RS-11 « garder à bord ») : en transit, sans alerte.
      {
        truck_id: t120.id,
        compartment_id: t120.compartments[0].id,
        product_id: gasoil,
        origin_depot_id: bon,
        volume_l: 7000,
        since: at(26),
        trip_id: "trip-120-0",
        unsettled: false,
      },
    ],
    plannedLoadings: [
      { depot_id: dla, product_id: gasoil, at: minute(now + 22 * HOUR), volume_l: 36000 },
      { depot_id: dla, product_id: superP, at: minute(now + 22 * HOUR), volume_l: 24000 },
    ],
    received: [],
  };
}

/* ------------------------------------------------------------------ calculs */

const time = (iso: string) => Date.parse(iso);
const live = (m: Movement) => m.status !== "cancelled";

/** Déplaçable constaté à `at` (réceptions prévues exclues) ; `null` sans inventaire. */
function movableAt(state: StockMockState, depotId: string, productId: string, at: number, strict = false) {
  const counts = state.movements
    .filter(
      (m) =>
        m.kind === "count" &&
        live(m) &&
        m.depot_id === depotId &&
        m.product_id === productId &&
        (strict ? time(m.occurred_at) < at : time(m.occurred_at) <= at),
    )
    .sort((a, b) => time(a.occurred_at) - time(b.occurred_at));
  const last = counts[counts.length - 1];
  if (!last) return { value: null, last: null };
  const from = time(last.occurred_at);
  let value = last.count_l ?? last.volume_l;
  for (const m of state.movements) {
    if (!live(m) || m.status !== "done" || m.product_id !== productId || m.depot_id !== depotId) continue;
    const when = time(m.occurred_at);
    if (when <= from || when > at) continue;
    if (m.kind === "receipt" || m.kind === "return") value += m.volume_l;
    if (m.kind === "loading") value -= m.volume_l;
  }
  return { value, last };
}

function depotRow(
  source: Db,
  state: StockMockState,
  depotId: string,
  productId: string,
  at: number,
): StockDepotOut {
  const now = Date.now();
  const depot = source.depots.find((d) => d.id === depotId);
  const product = source.products.find((p) => p.id === productId);
  const future = at > now;
  const constated = movableAt(state, depotId, productId, future ? now : at);
  let movable = constated.value;
  if (movable !== null && future) {
    // RS-07 : constaté maintenant + réceptions prévues avant `at` − chargements planifiés avant `at`.
    for (const m of state.movements) {
      if (
        m.kind === "receipt" &&
        m.status === "planned" &&
        m.depot_id === depotId &&
        m.product_id === productId
      )
        if (time(m.occurred_at) <= at) movable += m.volume_l;
    }
    for (const loading of state.plannedLoadings) {
      if (loading.depot_id === depotId && loading.product_id === productId && time(loading.at) <= at)
        movable -= loading.volume_l;
    }
  }
  const inTransit = state.onBoard
    .filter((line) => line.origin_depot_id === depotId && line.product_id === productId)
    .reduce((sum, line) => sum + line.volume_l, 0);
  const planned = state.movements
    .filter(
      (m) =>
        m.kind === "receipt" &&
        m.status === "planned" &&
        m.depot_id === depotId &&
        m.product_id === productId &&
        time(m.occurred_at) > at,
    )
    .reduce((sum, m) => sum + m.volume_l, 0);
  return {
    depot_id: depotId,
    depot_code: depot?.code ?? "?",
    product_id: productId,
    product_code: product?.code ?? "?",
    at: new Date(at).toISOString(),
    movable_l: movable,
    in_transit_l: inTransit,
    real_l: movable === null ? null : movable + inTransit,
    last_count_at: constated.last?.occurred_at ?? null,
    last_count_variance_l: constated.last?.variance_l ?? null,
    planned_receipts_l: planned,
  };
}

function toOut(source: Db, m: Movement): StockMovementOut {
  const truck = source.trucks.find((t) => t.id === m.truck_id);
  return {
    id: m.id,
    kind: m.kind,
    status: m.status,
    occurred_at: m.occurred_at,
    created_at: m.created_at,
    product_id: m.product_id,
    product_code: source.products.find((p) => p.id === m.product_id)?.code ?? "?",
    volume_l: m.volume_l,
    depot_id: m.depot_id,
    depot_code: source.depots.find((d) => d.id === m.depot_id)?.code ?? null,
    origin_depot_code: null,
    truck_id: m.truck_id,
    truck_plate: truck?.plate ?? null,
    compartment_position: truck?.compartments.find((c) => c.id === m.compartment_id)?.position ?? null,
    to_truck_plate: source.trucks.find((t) => t.id === m.to_truck_id)?.plate ?? null,
    to_compartment_position: null,
    station_code: m.station_code,
    trip_id: m.trip_id,
    event_id: m.event_id,
    cancels_id: m.cancels_id,
    reason: m.reason,
    variance_l: m.variance_l,
    actor_name: m.actor_name,
  };
}

function lineOut(source: Db, line: Line): OnBoardOut {
  const truck = source.trucks.find((t) => t.id === line.truck_id);
  return {
    truck_id: line.truck_id,
    truck_plate: truck?.plate ?? "?",
    compartment_id: line.compartment_id,
    compartment_position: truck?.compartments.find((c) => c.id === line.compartment_id)?.position ?? 0,
    product_id: line.product_id,
    product_code: source.products.find((p) => p.id === line.product_id)?.code ?? "?",
    origin_depot_id: line.origin_depot_id,
    origin_depot_code: source.depots.find((d) => d.id === line.origin_depot_id)?.code ?? null,
    volume_l: line.volume_l,
    since: line.since,
    trip_id: line.trip_id,
    unsettled: line.unsettled,
  };
}

/** Lignes « produit à bord non soldé » : base de l'alerte `on_board_unsettled` des doublures du tableau de bord. */
export function unsettledTrucks(state: StockMockState, source: Db = db) {
  const trucks = new Map<string, { truck_id: string; plate: string; volume_l: number }>();
  for (const line of state.onBoard.filter((l) => l.unsettled)) {
    const entry = trucks.get(line.truck_id) ?? {
      truck_id: line.truck_id,
      plate: source.trucks.find((t) => t.id === line.truck_id)?.plate ?? "?",
      volume_l: 0,
    };
    entry.volume_l += line.volume_l;
    trucks.set(line.truck_id, entry);
  }
  return [...trucks.values()];
}

/* ------------------------------------------------------------------ doublures */

export interface StockMocks {
  /** État courant (reconstruit si le jeu commun a été réinitialisé). */
  state: () => StockMockState;
  handlers: HttpHandler[];
}

export function createStockMocks(
  seed: (source: Db) => StockMockState = (source) => seedStock(source),
): StockMocks {
  let builtFrom: Db | null = null;
  let current: StockMockState | null = null;
  const state = () => {
    if (builtFrom !== db || !current) {
      builtFrom = db;
      current = seed(db);
    }
    return current;
  };
  const path = (request: Request) => new URL(request.url).pathname.replace(/^.*\/api\/v1/, "");
  const record = (request: Request, body: Record<string, unknown>) =>
    state().received.push({ path: path(request), body });
  const nowIso = () => minute(Date.now());

  const handlers: HttpHandler[] = [
    http.get(`${API}/stock/depots`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const raw = new URL(request.url).searchParams.get("at");
      const at = raw ? time(raw) : Date.now();
      const s = state();
      const rows: StockDepotOut[] = [];
      for (const depot of db.depots.filter((d) => d.active && !d.deleted_at)) {
        for (const product of db.products) {
          const touched =
            s.movements.some((m) => m.depot_id === depot.id && m.product_id === product.id) ||
            s.onBoard.some((l) => l.origin_depot_id === depot.id && l.product_id === product.id);
          if (touched) rows.push(depotRow(db, s, depot.id, product.id, at));
        }
      }
      return HttpResponse.json({ items: rows, total: rows.length, limit: 500, offset: 0 });
    }),

    http.get(`${API}/stock/movements`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const params = new URL(request.url).searchParams;
      const from = params.get("from");
      const to = params.get("to");
      const depotId = params.get("depot_id");
      const productId = params.get("product_id");
      const truckId = params.get("truck_id");
      const kind = params.get("kind");
      const rows = state()
        .movements.filter(
          (m) =>
            (!from || time(m.occurred_at) >= time(from)) &&
            (!to || time(m.occurred_at) < time(to)) &&
            (!depotId || m.depot_id === depotId) &&
            (!productId || m.product_id === productId) &&
            (!truckId || m.truck_id === truckId || m.to_truck_id === truckId) &&
            (!kind || m.kind === kind),
        )
        .sort((a, b) => time(b.occurred_at) - time(a.occurred_at))
        .map((m) => toOut(db, m));
      const url = new URL(request.url);
      for (const key of ["from", "to", "depot_id", "product_id", "truck_id", "kind"])
        url.searchParams.delete(key);
      return HttpResponse.json(paginate(new Request(url), rows));
    }),

    http.post(`${API}/stock/counts`, async ({ request }) => {
      const user = authorize(request, ["supply"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      record(request, body);
      const value = Number(body.movable_l);
      if (!Number.isFinite(value) || value < 0)
        return validation([{ field: "movable_l", message: "Le volume doit être positif ou nul." }]);
      const s = state();
      const occurredAt = typeof body.occurred_at === "string" ? body.occurred_at : nowIso();
      const before = movableAt(
        s,
        String(body.depot_id),
        String(body.product_id),
        time(occurredAt),
        true,
      ).value;
      const variance = before === null ? null : value - before;
      const movement: Movement = {
        id: newId("mv"),
        kind: "count",
        status: "done",
        occurred_at: occurredAt,
        created_at: nowIso(),
        product_id: String(body.product_id),
        volume_l: value,
        count_l: value,
        depot_id: String(body.depot_id),
        truck_id: null,
        compartment_id: null,
        to_truck_id: null,
        station_code: null,
        trip_id: null,
        event_id: null,
        cancels_id: null,
        reason: null,
        variance_l: variance,
        actor_name: user.full_name,
      };
      s.movements.push(movement);
      return HttpResponse.json({ movement_id: movement.id, variance_l: variance });
    }),

    http.post(`${API}/stock/receipts`, async ({ request }) => {
      const user = authorize(request, ["supply"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      record(request, body);
      const movement: Movement = {
        id: newId("mv"),
        kind: "receipt",
        status: "planned",
        occurred_at: String(body.expected_at),
        created_at: nowIso(),
        product_id: String(body.product_id),
        volume_l: Number(body.volume_l),
        count_l: null,
        depot_id: String(body.depot_id),
        truck_id: null,
        compartment_id: null,
        to_truck_id: null,
        station_code: null,
        trip_id: null,
        event_id: null,
        cancels_id: null,
        reason: null,
        variance_l: null,
        actor_name: user.full_name,
      };
      state().movements.push(movement);
      return HttpResponse.json(toOut(db, movement), { status: 201 });
    }),

    http.post(`${API}/stock/receipts/:id/confirm`, async ({ request, params }) => {
      const user = authorize(request, ["supply"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      record(request, body);
      const movement = state().movements.find((m) => m.id === params.id && m.kind === "receipt");
      if (!movement) return notFound("Réception");
      if (movement.status !== "planned")
        return errorResponse(409, "conflict", "Cette réception n'est plus en attente de confirmation.");
      movement.status = "done";
      movement.volume_l = Number(body.volume_l);
      movement.occurred_at = String(body.occurred_at);
      return HttpResponse.json(toOut(db, movement));
    }),

    http.post(`${API}/stock/movements/:id/cancel`, async ({ request, params }) => {
      const user = authorize(request, ["supply", "dispatcher"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      record(request, body);
      const reason = typeof body.reason === "string" ? body.reason.trim() : "";
      if (!reason) return validation([{ field: "reason", message: "Le motif est obligatoire." }]);
      const s = state();
      const movement = s.movements.find((m) => m.id === params.id);
      if (!movement) return notFound("Mouvement");
      if (movement.status === "cancelled" || movement.kind === "adjustment")
        return errorResponse(409, "conflict", "Ce mouvement ne peut plus être annulé.");
      movement.status = "cancelled";
      const adjustment: Movement = {
        ...movement,
        id: newId("mv"),
        kind: "adjustment",
        status: "done",
        occurred_at: nowIso(),
        created_at: nowIso(),
        cancels_id: movement.id,
        reason,
        variance_l: null,
        actor_name: user.full_name,
      };
      s.movements.push(adjustment);
      return HttpResponse.json(toOut(db, adjustment));
    }),

    http.get(`${API}/stock/on-board`, ({ request }) => {
      const user = authenticate(request);
      if (user instanceof Response) return user;
      const params = new URL(request.url).searchParams;
      const truckId = params.get("truck_id");
      const unsettled = params.get("unsettled");
      const rows = state()
        .onBoard.filter(
          (line) =>
            (!truckId || line.truck_id === truckId) &&
            (unsettled === null || String(line.unsettled) === unsettled),
        )
        .map((line) => lineOut(db, line));
      return HttpResponse.json({ items: rows, total: rows.length, limit: 500, offset: 0 });
    }),

    http.post(`${API}/trucks/:id/on-board/settle`, async ({ request, params }) => {
      const user = authorize(request, ["dispatcher"]);
      if (user instanceof Response) return user;
      const body = await readJson(request);
      record(request, body);
      const s = state();
      const truckId = String(params.id);
      const ids = Array.isArray(body.compartment_ids) ? (body.compartment_ids as string[]) : null;
      const lines = s.onBoard.filter(
        (line) => line.truck_id === truckId && (!ids || ids.includes(line.compartment_id)),
      );
      if (lines.length === 0)
        return errorResponse(409, "nothing_on_board", "Aucun produit à bord dans ces compartiments.");
      const outcome = String(body.outcome);
      const occurredAt = typeof body.occurred_at === "string" ? body.occurred_at : nowIso();
      if (outcome === "return" && !body.depot_id)
        return validation([{ field: "depot_id", message: "Le dépôt de retour est obligatoire." }]);
      if (outcome === "transfer" && !body.to_truck_id)
        return validation([{ field: "to_truck_id", message: "Le camion d'arrivée est obligatoire." }]);
      if (outcome === "loss" && !(typeof body.reason === "string" && body.reason.trim()))
        return validation([{ field: "reason", message: "Le motif est obligatoire pour une perte." }]);
      const map = (body.to_compartments ?? {}) as Record<string, string>;
      const eventId = newId("ev");
      const created: string[] = [];
      // Lignes soldées, avant transbordement (forme `OnBoardItemOut`).
      const settled = lines.map((line) => ({
        ...lineOut(db, line),
        to_truck_id: outcome === "transfer" ? String(body.to_truck_id) : null,
        to_compartment_id: outcome === "transfer" ? (map[line.compartment_id] ?? null) : null,
        fate: null,
      }));
      for (const line of lines) {
        if (outcome === "keep") {
          line.unsettled = false;
          continue;
        }
        const movement: Movement = {
          id: newId("mv"),
          kind: outcome as StockMovementKind,
          status: "done",
          occurred_at: occurredAt,
          created_at: nowIso(),
          product_id: line.product_id,
          volume_l: line.volume_l,
          count_l: null,
          depot_id: outcome === "return" ? String(body.depot_id) : null,
          truck_id: line.truck_id,
          compartment_id: line.compartment_id,
          to_truck_id: outcome === "transfer" ? String(body.to_truck_id) : null,
          station_code: null,
          trip_id: line.trip_id,
          event_id: eventId,
          cancels_id: null,
          reason: outcome === "loss" ? String(body.reason) : null,
          variance_l: null,
          actor_name: user.full_name,
        };
        s.movements.push(movement);
        created.push(movement.id);
        if (outcome === "transfer") {
          line.truck_id = String(body.to_truck_id);
          line.compartment_id = map[line.compartment_id] ?? line.compartment_id;
          line.unsettled = false;
        }
      }
      if (outcome !== "keep" && outcome !== "transfer")
        s.onBoard = s.onBoard.filter((line) => !lines.includes(line));
      const out: OnBoardSettleOut = {
        event: {
          id: eventId,
          day: todayLocal(),
          type: "on_board_outcome",
          type_label: "Issue du produit à bord",
          action: outcome,
          summary: `Issue du produit à bord : ${outcome}.`,
          occurred_at: occurredAt,
          created_at: nowIso(),
          actor_id: user.id,
          actor_name: user.full_name,
          truck_plate: settled[0]?.truck_plate ?? null,
          payload: {},
        },
        truck_id: truckId,
        outcome: outcome as OnBoardSettleOut["outcome"],
        movement_ids: created,
        settled,
      };
      return HttpResponse.json(out);
    }),
  ];
  return { state, handlers };
}
