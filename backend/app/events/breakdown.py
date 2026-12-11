"""Panne de camion : quatre options (addendum V2 §5, RP-01 à RP-06) — lot V4.

- RP-01 `reload_at_depot` : comportement du lot L10 (`service.truck_breakdown`), le produit à bord reste
  en transit sur le camion en panne (RS-12) ;
- RP-02 `transfer_on_site` : un camion de remplacement rejoint le lieu de la panne (après sa tournée en
  cours), reçoit le produit (mouvements `transfer`) et livre les arrêts restants sans passer au dépôt ;
- RP-03 `repair_on_site` : la même tournée reprend du lieu de la panne après le délai de dépannage ;
- RP-04 `loss` : le produit à bord est perdu (mouvements `loss`), les arrêts non livrés repassent
  `confirmed` (reliquat).

Mêmes principes que le lot L10 : on travaille sur une nouvelle version (RM-18) ; le remplaçant est jugé
par simulation passée à `rules.check_plan` ; la version est publiée d'office sans violation bloquante
(L10-2). Horaires d'une tournée hors dépôt : `TripD.start_location`, `loads_at_depot = False`,
`on_board` (CONTRATS §9.1), calculés par `timing.schedule_trip` (lot V3).
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.availability import service as availability_service
from app.core.enums import (
    BreakdownOption,
    EventType,
    OnBoardOutcome,
    OrderStatus,
    Severity,
    StopStatus,
    TripStatus,
    UnservedReason,
)
from app.core.errors import ConflictError, RuleViolationError, ValidationAppError
from app.core.geo import latlon, point
from app.core.time import format_local_hm, utcnow
from app.events import journal, onboard
from app.events import service as svc
from app.events.schemas import (
    AffectedStopOut,
    BreakdownCandidateOut,
    BreakdownOptionOut,
    BreakdownOptionsOut,
    EventResultOut,
    LocationIn,
    LocationOut,
    OnBoardItemOut,
    ReasonOut,
    RuleIssueOut,
    TruckBreakdownIn,
)
from app.orders import service as orders_service
from app.orders.models import Order
from app.planning import checking, mapping
from app.planning import service as planning_service
from app.planning.checking import load_plan, log_event
from app.planning.domain import CompartmentLoadD, TripD, ViolationD
from app.planning.engine.distance_matrix import haversine_matrix
from app.planning.models import Plan, Stop, Trip, TripCompartmentLoad, UnservedOrder
from app.referentials.models import Depot, Driver, Station, Truck
from app.stock import service as stock

RULE_CODES = {
    BreakdownOption.RELOAD_AT_DEPOT: "RP-01",
    BreakdownOption.TRANSFER_ON_SITE: "RP-02",
    BreakdownOption.REPAIR_ON_SITE: "RP-03",
    BreakdownOption.LOSS: "RP-04",
}
LABELS = {
    BreakdownOption.RELOAD_AT_DEPOT: "Rechargement au dépôt",
    BreakdownOption.TRANSFER_ON_SITE: "Transbordement sur place",
    BreakdownOption.REPAIR_ON_SITE: "Dépannage sur place",
    BreakdownOption.LOSS: "Perte du produit",
}
FATES = {
    BreakdownOption.RELOAD_AT_DEPOT: "reste en transit sur le camion en panne jusqu'à son issue (RS-12)",
    BreakdownOption.TRANSFER_ON_SITE: "transbordé sur le camion de remplacement",
    BreakdownOption.REPAIR_ON_SITE: "reste à bord et sera livré",
    BreakdownOption.LOSS: "déclaré perdu",
}
OPEN_TRIP = (TripStatus.PLANNED, TripStatus.AT_DEPOT, TripStatus.LOADED)
EPSILON_L = 0.5


# --------------------------------------------------------------------------- lieu de la panne (RP-05)


def _mix(a: tuple[float, float], b: tuple[float, float], fraction: float) -> tuple[float, float]:
    return a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction


async def breakdown_location(
    session: AsyncSession, trip: Trip, occurred: datetime, given: LocationIn | None
) -> LocationOut:
    """RP-05 : coordonnées saisies ; à défaut, position estimée entre le dernier arrêt fait et le suivant,
    au prorata du temps écoulé (heures réelles si connues, sinon prévues). Tournée pas encore partie :
    le dépôt."""
    if given is not None:
        return LocationOut(lat=given.lat, lon=given.lon, source="gps", label="coordonnées GPS saisies")
    depot = await session.get(Depot, trip.depot_id)
    depot_point = latlon(depot.location)
    stops = sorted(trip.stops, key=lambda s: s.seq)
    done = [s for s in stops if s.status != StopStatus.PENDING]
    pending = [s for s in stops if s.status == StopStatus.PENDING]
    if TripStatus(trip.status) in OPEN_TRIP and not done:
        return LocationOut(
            lat=depot_point[0], lon=depot_point[1], source="depot", label=f"au dépôt {depot.code}"
        )
    station_ids = {s.station_id for s in stops}
    stations = {
        s.id: s for s in (await session.execute(select(Station).where(Station.id.in_(station_ids)))).scalars()
    }
    if done:
        last = done[-1]
        start_point, start_label = latlon(stations[last.station_id].location), stations[last.station_id].code
        t0 = last.actual_departure_at or last.planned_departure_at
    else:
        start_point, start_label = depot_point, f"le dépôt {depot.code}"
        t0 = trip.actual_depart_at or trip.planned_depart_at
    if pending:
        nxt = pending[0]
        end_point, end_label = latlon(stations[nxt.station_id].location), stations[nxt.station_id].code
        t1 = nxt.planned_arrival_at
    else:
        end_point, end_label, t1 = depot_point, f"le dépôt {depot.code}", trip.planned_return_at
    fraction = 0.5
    if t0 is not None and t1 is not None and t1 > t0:
        fraction = min(max((occurred - t0) / (t1 - t0), 0.0), 1.0)
    lat, lon = _mix(start_point, end_point, fraction)
    return LocationOut(
        lat=round(lat, 6),
        lon=round(lon, 6),
        source="estimated",
        label=f"position estimée entre {start_label} et {end_label}",
    )


# --------------------------------------------------------------------------- simulations


def _split(ctx: svc.SimContext, origin_ref: str) -> tuple[list[TripD], TripD, list, bool]:
    """Copie des tournées ; la tournée d'origine perd ses arrêts `pending` (renvoyés)."""
    trips = copy.deepcopy(ctx.trips)
    origin = next(t for t in trips if t.ref == origin_ref)
    pending = [s for s in origin.stops if s.status == StopStatus.PENDING.value]
    origin.stops = [s for s in origin.stops if s.status != StopStatus.PENDING.value]
    for index, stop in enumerate(origin.stops, start=1):
        stop.seq = index
    keep = svc.origin_kept(bool(origin.stops), ctx.status[origin_ref], origin_ref in ctx.loaded)
    if not keep:
        trips.remove(origin)
    return trips, origin, pending, keep


def _loads(lines: list[stock.OnBoardLine], mapping_: dict[uuid.UUID, uuid.UUID] | None = None):
    out = []
    for line in lines:
        compartment = mapping_.get(line.compartment_id) if mapping_ is not None else line.compartment_id
        if compartment is None:
            continue
        out.append(CompartmentLoadD(str(compartment), str(line.product_id), float(line.volume_l)))
    return out


def simulate_transfer(
    ctx: svc.SimContext,
    origin_ref: str,
    truck_id: str,
    driver_id: str | None,
    arrival_s: int,
    location: tuple[float, float],
    on_board: list[CompartmentLoadD],
) -> svc.Simulation:
    """RP-02 : les arrêts `pending` partent sur une tournée du camion de remplacement qui démarre au lieu
    de la panne (`start_s` = arrivée sur place), sans chargement au dépôt, avec le produit transbordé."""
    trips, origin, pending, keep = _split(ctx, origin_ref)
    start = arrival_s
    if keep and driver_id and origin.driver_id == driver_id:
        # Même chauffeur : pas avant la fin (prévue) de la tournée d'origine, comme RP-01 (L10-7).
        checking.schedule_all(trips, ctx.problem, ctx.matrix)
        start = max(start, origin.return_s)
    target = TripD(
        seq=max(t.seq for t in ctx.trips) + 1,
        truck_id=truck_id,
        depot_id=origin.depot_id,
        driver_id=driver_id,
        start_s=start,
        stops=pending,
        start_location=location,
        loads_at_depot=False,
        transfer_at_start=True,
        on_board=on_board,
    )
    for index, stop in enumerate(target.stops, start=1):
        stop.seq = index
    trips.append(target)
    checking.schedule_all(trips, ctx.problem, ctx.matrix)
    return svc._issues(
        ctx, trips, target, svc.TRUCK_CODES | svc.DRIVER_CODES, truck_id=truck_id, driver_id=driver_id
    )


def simulate_repair(
    ctx: svc.SimContext,
    trip_ref: str,
    start_s: int,
    location: tuple[float, float],
    on_board: list[CompartmentLoadD],
) -> svc.Simulation:
    """RP-03 : la même tournée reprend du lieu de la panne à `start_s` (panne + délai de dépannage), sans
    repasser au dépôt, avec ses seuls arrêts restants. Aucune violation ne refuse l'option."""
    trips = copy.deepcopy(ctx.trips)
    target = next(t for t in trips if t.ref == trip_ref)
    target.stops = [s for s in target.stops if s.status == StopStatus.PENDING.value]
    for index, stop in enumerate(target.stops, start=1):
        stop.seq = index
    target.start_location = location
    target.loads_at_depot = False
    target.on_board = on_board
    target.start_s = start_s
    checking.schedule_all(trips, ctx.problem, ctx.matrix)
    return svc.Simulation(trips=trips, target=target, violations=svc._check(ctx, trips), issues=[])


def simulate_loss(ctx: svc.SimContext, origin_ref: str) -> svc.Simulation:
    """RP-04 : les arrêts `pending` sortent du plan (reliquat à replanifier)."""
    trips, origin, _, _ = _split(ctx, origin_ref)
    checking.schedule_all(trips, ctx.problem, ctx.matrix)
    return svc.Simulation(trips=trips, target=origin, violations=svc._check(ctx, trips), issues=[])


def new_violations(ctx: svc.SimContext, violations: list[ViolationD]) -> list[RuleIssueOut]:
    """Violations que l'option ajoute au plan (celles d'avant la panne sont écartées)."""
    out = []
    for v in violations:
        if svc._key(v) in ctx.baseline:
            continue
        out.append(
            RuleIssueOut(rule_code=v.rule_code, severity=v.severity, message=v.message, trip_seq=v.trip_seq)
        )
    return sorted(out, key=lambda i: (i.severity != Severity.BLOCKING, i.trip_seq or 0, i.rule_code))


# --------------------------------------------------------------------------- RP-02 : camion de remplacement


@dataclass
class Arrival:
    arrival_s: int
    busy_until_s: int | None
    from_depot_id: str


def replacement_arrival(
    ctx: svc.SimContext, truck_id: str, origin: TripD, event_s: int, location: tuple[float, float]
) -> Arrival:
    """Heure d'arrivée du camion de remplacement au lieu de la panne : depuis son dépôt, après sa
    tournée en cours s'il est en tournée à l'heure de la panne. Trajet : haversine × coefficient,
    vitesse moyenne paramétrée (comme le repli de la matrice, §7.2)."""
    free, busy, depot_id = event_s, None, None
    last_before = None
    for trip in ctx.trips:
        if trip.truck_id != truck_id or trip.ref == origin.ref:
            continue
        if ctx.status.get(trip.ref) == TripStatus.COMPLETED:
            continue
        if trip.start_s <= event_s < trip.return_s:
            free = max(free, trip.return_s)
            busy, depot_id = trip.return_s, trip.depot_id
        elif trip.return_s <= event_s and (last_before is None or trip.return_s > last_before.return_s):
            last_before = trip
    depot_id = depot_id or (last_before.depot_id if last_before else origin.depot_id)
    depot = ctx.problem.depot(depot_id)
    matrix = haversine_matrix([("from", depot.lat, depot.lon), ("to", *location)], ctx.problem.params)
    return Arrival(arrival_s=free + matrix.duration("from", "to"), busy_until_s=busy, from_depot_id=depot_id)


def coverage_gap(pending: list, lines: list[stock.OnBoardLine], mapped: dict) -> dict[str, float]:
    """Produit manquant (par produit) pour livrer les arrêts restants avec le seul produit transbordé."""
    needed: dict[str, float] = {}
    for stop in pending:
        for delivery in stop.deliveries:
            needed[delivery.product_id] = needed.get(delivery.product_id, 0.0) + delivery.planned_l
    moved: dict[str, float] = {}
    for line in lines:
        if line.compartment_id in mapped:
            moved[str(line.product_id)] = moved.get(str(line.product_id), 0.0) + float(line.volume_l)
    return {p: v - moved.get(p, 0.0) for p, v in needed.items() if v - moved.get(p, 0.0) > EPSILON_L}


@dataclass
class TransferPlan:
    truck: Truck
    matching: onboard.Matching
    arrival: Arrival
    gap: dict[str, float]
    simulation: svc.Simulation | None
    first: svc.Simulation | None


async def evaluate_transfer(
    session: AsyncSession,
    ctx: svc.SimContext,
    plan: Plan,
    origin: Trip,
    truck: Truck,
    lines: list[stock.OnBoardLine],
    location: tuple[float, float],
    event_s: int,
    occurred: datetime,
    *,
    driver_id: uuid.UUID | None = None,
    explicit: dict[uuid.UUID, uuid.UUID] | None = None,
    positions: dict[uuid.UUID, int] | None = None,
) -> TransferPlan:
    origin_d = next(t for t in ctx.trips if t.ref == str(origin.id))
    matching = onboard.match_compartments(
        lines,
        ctx.problem.truck(str(truck.id)),
        await onboard.on_board_lines(session, occurred, truck_id=truck.id),
        ctx.problem.params,
        explicit,
        positions,
    )
    pending_d = [s for s in origin_d.stops if s.status == StopStatus.PENDING.value]
    gap = coverage_gap(pending_d, lines, matching.mapping)
    arrival = replacement_arrival(ctx, str(truck.id), origin_d, event_s, location)
    candidates = await svc._driver_candidates(session, plan, origin, truck, driver_id)
    chosen = first = None
    for candidate in candidates:
        simulation = simulate_transfer(
            ctx,
            str(origin.id),
            str(truck.id),
            str(candidate),
            arrival.arrival_s,
            location,
            _loads(lines, matching.mapping),
        )
        first = first or simulation
        if not simulation.issues:
            chosen = simulation
            break
    if first is None:
        first = simulate_transfer(
            ctx,
            str(origin.id),
            str(truck.id),
            None,
            arrival.arrival_s,
            location,
            _loads(lines, matching.mapping),
        )
    return TransferPlan(truck, matching, arrival, gap, chosen, first)


# --------------------------------------------------------------------------- déclaration


def _payload_base(
    option: BreakdownOption,
    payload: TruckBreakdownIn,
    broken: Truck,
    location: LocationOut,
    items: list[OnBoardItemOut],
    located: svc.Located,
) -> dict:
    return {
        "action": "truck_breakdown",
        "option": option.value,
        "rule_code": RULE_CODES[option],
        "reason": payload.reason,
        "broken_truck_id": str(broken.id),
        "broken_truck_plate": broken.plate,
        "location": location.model_dump(),
        "on_board": [item.model_dump(mode="json") for item in items],
        "on_board_l": round(sum(item.volume_l for item in items), 2),
        "source_trip_id": str(located.source_trip_id),
        "from_plan_id": str(located.previous.id) if located.previous else None,
        "from_version": located.previous.version if located.previous else None,
    }


async def make_unavailable(
    session: AsyncSession,
    plan: Plan,
    broken: Truck,
    occurred: datetime,
    tz_name: str,
    origin_seq: int,
    note: str,
) -> str:
    """RP-06 : marque du jour (RM-04, comme L10-3) et indisponibilité jusqu'à remise en service (lot V5)."""
    hm = format_local_hm(occurred, tz_name)
    reason = f"Panne déclarée à {hm} (tournée {origin_seq})" + (f" : {note}" if note else "")
    await svc.mark_unavailable(session, plan, truck_id=broken.id, reason=reason)
    return reason


def _note(payload: TruckBreakdownIn) -> str:
    return payload.reason.strip() if payload.reason and payload.reason.strip() else ""


async def declare(session: AsyncSession, payload: TruckBreakdownIn) -> EventResultOut:
    """RP-02, RP-03 ou RP-04 (RP-01 : `service.truck_breakdown`)."""
    option = payload.option
    occurred = payload.occurred_at or utcnow()
    if option == BreakdownOption.REPAIR_ON_SITE and payload.repair_delay_min is None:
        raise ValidationAppError(
            "Dépannage sur place : indiquez le délai estimé de dépannage.",
            details=[{"field": "repair_delay_min", "message": "Obligatoire pour l'option RP-03."}],
        )
    if option == BreakdownOption.LOSS and not (payload.loss_reason and payload.loss_reason.strip()):
        raise ValidationAppError(
            "Perte : le motif est obligatoire.",
            details=[{"field": "loss_reason", "message": "Obligatoire pour l'option RP-04."}],
        )
    transfer_truck_id = payload.transfer_truck_id or payload.replacement_truck_id
    if option == BreakdownOption.TRANSFER_ON_SITE and transfer_truck_id is None:
        raise ValidationAppError(
            "Transbordement : indiquez le camion de remplacement.",
            details=[{"field": "transfer_truck_id", "message": "Obligatoire pour l'option RP-02."}],
        )
    truck = await svc._truck(session, transfer_truck_id) if transfer_truck_id else None
    if payload.replacement_driver_id is not None:
        await svc._driver(session, payload.replacement_driver_id)

    located = await svc.locate(session, payload.trip_id, reason="Panne de camion")
    plan, origin = located.plan, located.trip
    svc._ensure_replaceable(origin)
    if truck is not None and truck.id == origin.truck_id:
        raise ValidationAppError(
            "Le camion de remplacement doit être différent du camion en panne.",
            details=[{"field": "transfer_truck_id", "message": "Camion identique à celui de la tournée."}],
        )
    broken = await session.get(Truck, origin.truck_id)
    location = await breakdown_location(session, origin, occurred, payload.location)
    lines = await onboard.on_board_lines(session, occurred, truck_id=broken.id)
    lab = await onboard.labels(session, lines, [truck.id] if truck else [])
    ctx = await svc.build_context(session, plan)
    event_s = svc.event_seconds(ctx, occurred)
    if option == BreakdownOption.TRANSFER_ON_SITE:
        return await _transfer(
            session, payload, located, ctx, broken, truck, lines, lab, location, occurred, event_s
        )
    if option == BreakdownOption.REPAIR_ON_SITE:
        return await _repair(session, payload, located, ctx, broken, lines, lab, location, occurred, event_s)
    return await _loss(session, payload, located, ctx, broken, lines, lab, location, occurred)


async def _finish(
    session: AsyncSession,
    payload: TruckBreakdownIn,
    located: svc.Located,
    plan: Plan,
    event_payload: dict,
    summary_head: str,
    *,
    trip_id: uuid.UUID,
    occurred: datetime,
    settle: dict | None,
) -> tuple[Plan, object, bool, list[uuid.UUID]]:
    """Recontrôle, publication (L10-2), journal, puis mouvements de stock rattachés à l'événement."""
    await session.flush()
    await planning_service.recheck_plan(session, plan.id)
    plan = await load_plan(session, plan.id)
    publish = svc.will_publish(plan, payload.publish, located.created)
    summary = summary_head + " " + svc.status_sentence(plan, publish)
    full = {
        **event_payload,
        "summary": summary,
        "published": publish,
        "blocking_count": svc.blocking_count(plan),
    }
    event = log_event(session, plan, EventType.TRUCK_BREAKDOWN, full, trip_id=trip_id)
    event.occurred_at = occurred
    await session.flush()
    movement_ids: list[uuid.UUID] = []
    if settle is not None:
        movement_ids = list(await stock.settle_on_board(session, event_id=event.id, **settle))
        event.payload = {**event.payload, "movement_ids": [str(m) for m in movement_ids]}
        await session.flush()
    if event_payload.get("unavailable_until_repaired"):
        opened = await onboard.open_truck_unavailability(
            session,
            uuid.UUID(event_payload["broken_truck_id"]),
            occurred,
            event_payload["unavailability_reason"],
            event.id,
        )
        event.payload = {**event.payload, "period_opened": opened}
        await session.flush()
    return plan, event, publish, movement_ids


async def _result(
    session: AsyncSession,
    located: svc.Located,
    plan: Plan,
    event,
    publish: bool,
    *,
    option: BreakdownOption,
    location: LocationOut,
    items: list[OnBoardItemOut],
    movement_ids: list[uuid.UUID],
    origin_id: uuid.UUID | None,
    new_trip_id: uuid.UUID | None,
    trip_id: uuid.UUID,
    truck_id: uuid.UUID,
    driver_id: uuid.UUID | None,
    transferred: list[uuid.UUID],
    kept: list[uuid.UUID],
    broken_id: uuid.UUID,
    released: list[uuid.UUID] | None = None,
) -> EventResultOut:
    result = await svc.plan_result(
        session, plan.id, publish=publish, created=located.created, previous=located.previous
    )
    plan = await load_plan(session, plan.id)
    exclude = {i for i in (origin_id, new_trip_id, trip_id) if i}
    return EventResultOut(
        **result.model_dump(),
        event=(await journal.events_out(session, [event]))[0],
        source_trip_id=located.source_trip_id,
        origin_trip_id=origin_id,
        new_trip_id=new_trip_id,
        trip_id=trip_id,
        truck_id=truck_id,
        driver_id=driver_id,
        transferred_stop_ids=transferred,
        kept_stop_ids=kept,
        other_impacted_trips=(
            svc._others(plan, exclude, truck_id=broken_id) if option != BreakdownOption.REPAIR_ON_SITE else []
        ),
        option=option,
        location=location,
        on_board=items,
        movement_ids=movement_ids,
        released_order_ids=released or [],
    )


def _move_pending(plan: Plan, origin: Trip, new_row: Trip) -> tuple[list[Stop], list[Stop]]:
    pending = svc._pending(origin)
    kept = [s for s in origin.stops if s.status != StopStatus.PENDING]
    plan.trips.append(new_row)
    for index, stop in enumerate(pending, start=1):
        origin.stops.remove(stop)
        new_row.stops.append(stop)
        stop.seq = index
    for index, stop in enumerate(sorted(kept, key=lambda s: s.seq), start=1):
        stop.seq = index
    return pending, kept


async def _transfer(
    session, payload, located, ctx, broken, truck, lines, lab, location, occurred, event_s
) -> EventResultOut:
    plan, origin = located.plan, located.trip
    if not lines:
        raise ConflictError(
            f"Aucun produit à bord connu du camion {broken.plate} : rien à transborder. "
            "Choisissez le rechargement au dépôt (RP-01).",
            code="nothing_on_board",
        )
    if payload.compartment_map is not None:
        unknown = set(payload.compartment_map) - {line.compartment_id for line in lines}
        if unknown:
            raise ValidationAppError(
                "Correspondance de compartiments invalide : compartiment sans produit à bord.",
                details=[{"field": "compartment_map", "message": str(c)} for c in sorted(unknown, key=str)],
            )
    evaluation = await evaluate_transfer(
        session,
        ctx,
        plan,
        origin,
        truck,
        lines,
        (location.lat, location.lon),
        event_s,
        occurred,
        driver_id=payload.replacement_driver_id,
        explicit=payload.compartment_map,
        positions=lab.positions,
    )
    if payload.compartment_map is not None and evaluation.matching.rejected:
        raise RuleViolationError(
            f"Transbordement impossible vers le camion {truck.plate} : compartiments incompatibles "
            "(RM-05, RM-06, RM-07).",
            onboard.rejection_details(evaluation.matching, lab),
        )
    if evaluation.gap:
        products = await _product_codes(session, evaluation.gap)
        raise RuleViolationError(
            f"Transbordement insuffisant vers le camion {truck.plate} : le produit transférable ne couvre "
            "pas les arrêts restants. Choisissez le rechargement au dépôt (RP-01).",
            onboard.rejection_details(evaluation.matching, lab)
            + [
                {
                    "rule_code": "RP-02",
                    "severity": Severity.BLOCKING.value,
                    "message": f"Il manque {journal.fmt_l(v)} de {products.get(p, '?')}.",
                }
                for p, v in evaluation.gap.items()
            ],
        )
    if evaluation.simulation is None:
        first = evaluation.first
        raise svc._rule_error(
            f"Le camion {truck.plate} ne peut pas reprendre la tournée {origin.seq}."
            if first.of(svc.TRUCK_CODES)
            else "Aucun chauffeur affectable pour la tournée de remplacement.",
            first.issues,
        )

    simulation = evaluation.simulation
    target = simulation.target
    tz_name = ctx.problem.params.timezone
    driver = await session.get(Driver, uuid.UUID(target.driver_id))
    new_row = Trip(
        seq=target.seq,
        truck_id=truck.id,
        driver_id=driver.id,
        depot_id=origin.depot_id,
        planned_start_at=mapping.to_utc(plan.day, target.start_s, tz_name),
        planned_depart_at=mapping.to_utc(plan.day, target.depart_s, tz_name),
        planned_return_at=mapping.to_utc(plan.day, target.return_s, tz_name),
        distance_m=int(target.distance_m),
        duration_s=int(target.duration_s),
        status=TripStatus.PLANNED,
        start_location=point(location.lat, location.lon),
        loads_at_depot=False,
        transfer_at_start=True,
        on_board=mapping.on_board_json(target),
    )
    # Répartition du produit transbordé dans le camion de remplacement (produit à bord au départ).
    for load in target.on_board:
        new_row.compartment_loads.append(
            TripCompartmentLoad(
                compartment_id=uuid.UUID(load.compartment_id),
                product_id=uuid.UUID(load.product_id),
                planned_l=Decimal(str(round(load.planned_l, 2))),
            )
        )
    pending, kept = _move_pending(plan, origin, new_row)
    origin_seq, origin_id = origin.seq, origin.id
    kept_origin = svc.origin_kept(bool(kept), TripStatus(origin.status), str(origin.id) in ctx.loaded)
    if kept_origin:
        origin.status = TripStatus.COMPLETED
    else:
        plan.trips.remove(origin)
    reason = await make_unavailable(session, plan, broken, occurred, tz_name, origin_seq, _note(payload))
    await session.flush()

    mapped = evaluation.matching.mapping
    moved = [line for line in lines if line.compartment_id in mapped]
    left = [line for line in lines if line.compartment_id not in mapped]
    items = [
        lab.item(
            line,
            to_truck_id=truck.id,
            to_compartment_id=mapped[line.compartment_id],
            fate=FATES[BreakdownOption.TRANSFER_ON_SITE],
        )
        for line in moved
    ] + [lab.item(line, fate=FATES[BreakdownOption.RELOAD_AT_DEPOT]) for line in left]
    hm = format_local_hm(occurred, tz_name)
    arrival = mapping.to_utc(plan.day, evaluation.arrival.arrival_s, tz_name)
    summary = (
        f"Panne du camion {broken.plate} (tournée {origin_seq}) à {hm}, {location.label} : transbordement "
        f"sur place vers le camion {truck.plate} (arrivée prévue à {format_local_hm(arrival, tz_name)}) de "
        f"{lab.describe(moved)} ; {len(pending)} arrêt(s) non livré(s) repris par la tournée {new_row.seq} "
        f"(chauffeur {driver.full_name}) sans passer au dépôt."
        + (f" Reste à bord du camion en panne : {lab.describe(left)}, issue à choisir." if left else "")
    )
    event_payload = {
        **_payload_base(BreakdownOption.TRANSFER_ON_SITE, payload, broken, location, items, located),
        "cargo": "transfer_on_site",
        "replacement_truck_id": str(truck.id),
        "replacement_truck_plate": truck.plate,
        "driver_id": str(driver.id),
        "driver_name": driver.full_name,
        "origin_trip_id": str(origin_id) if kept_origin else None,
        "origin_trip_seq": origin_seq,
        "origin_trip_kept": kept_origin,
        "new_trip_id": str(new_row.id),
        "new_trip_seq": new_row.seq,
        "arrival_at": arrival.isoformat(),
        "compartment_map": {str(k): str(v) for k, v in mapped.items()},
        "transferred_l": round(sum(float(line.volume_l) for line in moved), 2),
        "left_on_board_l": round(sum(float(line.volume_l) for line in left), 2),
        "transferred_stops": len(pending),
        "kept_stops": len(kept),
        "related_trip_ids": sorted({str(located.source_trip_id), str(origin_id), str(new_row.id)}),
        "unavailable_until_repaired": True,
        "unavailability_reason": reason,
    }
    settle = {
        "truck_id": broken.id,
        "outcome": OnBoardOutcome.TRANSFER,
        "occurred_at": occurred,
        "compartment_ids": [line.compartment_id for line in moved],
        "to_truck_id": truck.id,
        "to_compartments": dict(mapped),
    }
    plan, event, publish, movement_ids = await _finish(
        session,
        payload,
        located,
        plan,
        event_payload,
        summary,
        trip_id=new_row.id,
        occurred=occurred,
        settle=settle,
    )
    return await _result(
        session,
        located,
        plan,
        event,
        publish,
        option=BreakdownOption.TRANSFER_ON_SITE,
        location=location,
        items=items,
        movement_ids=movement_ids,
        origin_id=origin_id if kept_origin else None,
        new_trip_id=new_row.id,
        trip_id=new_row.id,
        truck_id=truck.id,
        driver_id=driver.id,
        transferred=[s.id for s in pending],
        kept=[s.id for s in kept],
        broken_id=broken.id,
    )


async def _repair(
    session, payload, located, ctx, broken, lines, lab, location, occurred, event_s
) -> EventResultOut:
    plan, trip = located.plan, located.trip
    delay_s = payload.repair_delay_min * 60
    on_board = _loads(lines) or [
        CompartmentLoadD(str(x.compartment_id), str(x.product_id), float(x.planned_l))
        for x in trip.compartment_loads
    ]
    simulation = simulate_repair(ctx, str(trip.id), event_s + delay_s, (location.lat, location.lon), on_board)
    tz_name = ctx.problem.params.timezone
    trip.start_location = point(location.lat, location.lon)
    trip.loads_at_depot = False
    trip.on_board = mapping.on_board_json(simulation.target)
    trip.planned_start_at = mapping.to_utc(plan.day, simulation.target.start_s, tz_name)
    if lines:
        # Lignes de chargement de la reprise = produit encore à bord (le livré n'y est plus).
        trip.compartment_loads.clear()
        for load in on_board:
            trip.compartment_loads.append(
                TripCompartmentLoad(
                    compartment_id=uuid.UUID(load.compartment_id),
                    product_id=uuid.UUID(load.product_id),
                    planned_l=Decimal(str(round(load.planned_l, 2))),
                )
            )
    await session.flush()
    pending = svc._pending(trip)
    done = [s for s in trip.stops if s.status != StopStatus.PENDING]
    items = [lab.item(line, fate=FATES[BreakdownOption.REPAIR_ON_SITE]) for line in lines]
    hm = format_local_hm(occurred, tz_name)
    resume = occurred + timedelta(seconds=delay_s)
    summary = (
        f"Panne du camion {broken.plate} (tournée {trip.seq}) à {hm}, {location.label} : dépannage sur "
        f"place estimé à {payload.repair_delay_min} min ; la tournée reprend vers "
        f"{format_local_hm(resume, tz_name)} "
        f"pour {len(pending)} arrêt(s) restant(s), le produit reste à bord."
    )
    event_payload = {
        **_payload_base(BreakdownOption.REPAIR_ON_SITE, payload, broken, location, items, located),
        "cargo": "repair_on_site",
        "repair_delay_min": payload.repair_delay_min,
        "resume_at": resume.isoformat(),
        "trip_seq": trip.seq,
        "pending_stops": len(pending),
        "done_stops": len(done),
        "related_trip_ids": sorted({str(located.source_trip_id), str(trip.id)}),
        "unavailable_until_repaired": False,
    }
    trip_id, truck_id, driver_id = trip.id, trip.truck_id, trip.driver_id
    pending_ids, done_ids = [s.id for s in pending], [s.id for s in done]
    plan, event, publish, _ = await _finish(
        session,
        payload,
        located,
        plan,
        event_payload,
        summary,
        trip_id=trip_id,
        occurred=occurred,
        settle=None,
    )
    return await _result(
        session,
        located,
        plan,
        event,
        publish,
        option=BreakdownOption.REPAIR_ON_SITE,
        location=location,
        items=items,
        movement_ids=[],
        origin_id=trip_id,
        new_trip_id=None,
        trip_id=trip_id,
        truck_id=truck_id,
        driver_id=driver_id,
        transferred=pending_ids,
        kept=done_ids,
        broken_id=broken.id,
    )


async def _loss(session, payload, located, ctx, broken, lines, lab, location, occurred) -> EventResultOut:
    plan, origin = located.plan, located.trip
    tz_name = ctx.problem.params.timezone
    loss_reason = payload.loss_reason.strip()
    pending = svc._pending(origin)
    kept = [s for s in origin.stops if s.status != StopStatus.PENDING]
    order_ids = sorted({d.order_id for s in pending for d in s.deliveries}, key=str)
    for stop in pending:
        origin.stops.remove(stop)
    for index, stop in enumerate(sorted(kept, key=lambda s: s.seq), start=1):
        stop.seq = index
    origin_seq, origin_id = origin.seq, origin.id
    kept_origin = svc.origin_kept(bool(kept), TripStatus(origin.status), str(origin.id) in ctx.loaded)
    if kept_origin:
        origin.status = TripStatus.COMPLETED
    else:
        plan.trips.remove(origin)
    already = {u.order_id for u in plan.unserved}
    for order_id in order_ids:
        if order_id not in already:
            plan.unserved.append(
                UnservedOrder(
                    order_id=order_id,
                    reason_code=UnservedReason.OTHER,
                    reason_text=f"Produit perdu après la panne du camion {broken.plate} : à replanifier.",
                )
            )
    released = [
        o.id
        for o in (await session.execute(select(Order).where(Order.id.in_(order_ids)))).scalars()
        if o.status in (OrderStatus.PLANNED, OrderStatus.LOADED)
    ]
    await orders_service.release_to_confirmed(session, released)
    reason = await make_unavailable(session, plan, broken, occurred, tz_name, origin_seq, _note(payload))
    await session.flush()
    items = [lab.item(line, fate=FATES[BreakdownOption.LOSS]) for line in lines]
    hm = format_local_hm(occurred, tz_name)
    summary = (
        f"Panne du camion {broken.plate} (tournée {origin_seq}) à {hm}, {location.label} : produit à bord "
        + (
            f"déclaré perdu ({lab.describe(lines)}, motif : {loss_reason})"
            if lines
            else "déclaré perdu (aucun volume connu)"
        )
        + f" ; {len(pending)} arrêt(s) non livré(s), {len(order_ids)} commande(s) à replanifier."
    )
    event_payload = {
        **_payload_base(BreakdownOption.LOSS, payload, broken, location, items, located),
        "cargo": "loss",
        "loss_reason": loss_reason,
        "origin_trip_id": str(origin_id) if kept_origin else None,
        "origin_trip_seq": origin_seq,
        "origin_trip_kept": kept_origin,
        "removed_stops": len(pending),
        "kept_stops": len(kept),
        "released_order_ids": [str(i) for i in order_ids],
        "related_trip_ids": sorted({str(located.source_trip_id), str(origin_id)}),
        "unavailable_until_repaired": True,
        "unavailability_reason": reason,
    }
    settle = (
        {
            "truck_id": broken.id,
            "outcome": OnBoardOutcome.LOSS,
            "occurred_at": occurred,
            "compartment_ids": None,
            "reason": loss_reason,
        }
        if lines
        else None
    )
    plan, event, publish, movement_ids = await _finish(
        session,
        payload,
        located,
        plan,
        event_payload,
        summary,
        trip_id=origin_id if kept_origin else None,
        occurred=occurred,
        settle=settle,
    )
    return await _result(
        session,
        located,
        plan,
        event,
        publish,
        option=BreakdownOption.LOSS,
        location=location,
        items=items,
        movement_ids=movement_ids,
        origin_id=origin_id if kept_origin else None,
        new_trip_id=None,
        trip_id=origin_id if kept_origin else located.source_trip_id,
        truck_id=broken.id,
        driver_id=None,
        transferred=[],
        kept=[s.id for s in kept],
        broken_id=broken.id,
        released=order_ids,
    )


async def _product_codes(session: AsyncSession, ids) -> dict[str, str]:
    from app.referentials.models import Product

    rows = await session.execute(
        select(Product.id, Product.code).where(Product.id.in_([uuid.UUID(i) for i in ids]))
    )
    return {str(i): code for i, code in rows.all()}


# --------------------------------------------------------------------------- assistant (lecture seule)


def _affected(pending: list[Stop], codes: dict, simulation: svc.Simulation | None, plan: Plan, tz_name: str):
    arrivals = {}
    if simulation is not None:
        for stop in simulation.target.stops:
            arrivals[stop.ref] = mapping.to_utc(plan.day, stop.arrival_s, tz_name)
    return [
        AffectedStopOut(
            stop_id=s.id,
            seq=s.seq,
            station_id=s.station_id,
            station_code=codes.get(s.station_id),
            planned_l=float(sum(d.planned_l for d in s.deliveries)),
            planned_arrival_at=s.planned_arrival_at,
            simulated_arrival_at=arrivals.get(str(s.id)),
        )
        for s in pending
    ]


def _candidate(item, seqs: dict) -> BreakdownCandidateOut:
    truck = item.truck
    return BreakdownCandidateOut(
        truck_id=truck.id,
        plate=truck.plate,
        size=truck.size,
        carrier_name=item.carrier_name,
        total_capacity_l=float(sum(c.capacity_l for c in truck.compartments)),
        assigned_driver_id=item.driver.id if item.driver else None,
        assigned_driver_name=item.driver.full_name if item.driver else None,
        other_trip_seqs=sorted(seqs.get(truck.id, [])),
        eligible=False,
    )


def _sort(candidates: list[BreakdownCandidateOut]) -> list[BreakdownCandidateOut]:
    return sorted(
        candidates, key=lambda t: (not t.eligible, t.driver_required, bool(t.other_trip_seqs), t.plate)
    )


async def breakdown_options(
    session: AsyncSession,
    trip_id: uuid.UUID,
    *,
    occurred_at: datetime | None = None,
    location: LocationIn | None = None,
    repair_delay_min: int | None = None,
) -> BreakdownOptionsOut:
    """Les quatre options de panne, avec leurs conséquences calculées (addendum V2 §5). Rien n'est écrit."""
    occurred = occurred_at or utcnow()
    located = await svc.locate(session, trip_id)
    plan, trip = located.plan, located.trip
    brief = await svc.trip_brief(session, located, trip_id)
    broken = await session.get(Truck, trip.truck_id)
    where = await breakdown_location(session, trip, occurred, location)
    lines = await onboard.on_board_lines(session, occurred, truck_id=broken.id)
    lab = await onboard.labels(session, lines)
    on_board_items = [lab.item(line) for line in lines]
    pending = svc._pending(trip)
    codes = await svc._station_codes(session, pending)
    blocked = svc._blocked_reason(trip)
    if blocked is not None:
        options = [
            BreakdownOptionOut(
                option=o,
                rule_code=RULE_CODES[o],
                label=LABELS[o],
                available=False,
                reason_unavailable=blocked,
                summary=blocked,
            )
            for o in BreakdownOption
        ]
        return BreakdownOptionsOut(
            trip=brief, occurred_at=occurred, location=where, on_board=on_board_items, options=options
        )

    ctx = await svc.build_context(session, plan)
    event_s = svc.event_seconds(ctx, occurred)
    tz_name = ctx.problem.params.timezone
    resources = await availability_service.load_day_resources(session, plan.day)
    seqs: dict[uuid.UUID, list[int]] = {}
    for other in plan.trips:
        if other.id != trip.id and other.status != TripStatus.COMPLETED:
            seqs.setdefault(other.truck_id, []).append(other.seq)
    on_board_l = sum(float(line.volume_l) for line in lines)
    pending_l = float(sum(d.planned_l for s in pending for d in s.deliveries))

    def fate(o: BreakdownOption) -> list[OnBoardItemOut]:
        return [lab.item(line, fate=FATES[o]) for line in lines]

    # RP-01 — rechargement au dépôt
    rp01: list[BreakdownCandidateOut] = []
    best01: svc.Simulation | None = None
    for item in resources.trucks:
        if item.truck.id == trip.truck_id:
            continue
        option = _candidate(item, seqs)
        if item.block_reason:
            option.reasons = [ReasonOut(rule_code="RM-04", message=item.block_reason)]
        else:
            candidates = list(
                dict.fromkeys(d for d in (item.driver.id if item.driver else None, trip.driver_id) if d)
            )
            chosen, first = svc._pick_driver(ctx, trip, item.truck, candidates, event_s)
            if first is None:
                first = svc.simulate_breakdown(ctx, str(trip.id), str(item.truck.id), None, event_s)
            option.eligible = not first.of(svc.TRUCK_CODES)
            option.reasons = svc._reasons(first.of(svc.TRUCK_CODES))
            if chosen is not None:
                option.suggested_driver_id = uuid.UUID(chosen.target.driver_id)
                option.suggested_driver_name = next(
                    (
                        d.driver.full_name
                        for d in resources.drivers
                        if d.driver.id == option.suggested_driver_id
                    ),
                    None,
                )
                best01 = best01 or chosen
            option.driver_required = option.eligible and chosen is None
        rp01.append(option)
    rp01 = _sort(rp01)
    ok01 = any(c.eligible and not c.driver_required for c in rp01)
    best_plate = next((c.plate for c in rp01 if c.eligible and not c.driver_required), None)
    opt01 = BreakdownOptionOut(
        option=BreakdownOption.RELOAD_AT_DEPOT,
        rule_code="RP-01",
        label=LABELS[BreakdownOption.RELOAD_AT_DEPOT],
        available=ok01,
        reason_unavailable=None if ok01 else "Aucun camion de remplacement affectable avec un chauffeur.",
        replacement_truck_candidates=rp01,
        affected_stops=_affected(pending, codes, best01, plan, tz_name),
        on_board=fate(BreakdownOption.RELOAD_AT_DEPOT),
        violations=new_violations(ctx, best01.violations) if best01 else [],
        summary=(
            f"Les {len(pending)} arrêt(s) non livré(s) ({journal.fmt_l(pending_l)}) passent sur une tournée "
            f"du camion {best_plate} qui recharge au dépôt"
            + (
                f" ; {journal.fmt_l(on_board_l)} restent à bord du camion en panne, issue à choisir."
                if lines
                else "."
            )
            if ok01
            else "Aucun camion de remplacement ne peut recharger au dépôt et reprendre les arrêts."
        ),
    )

    # RP-02 — transbordement sur place
    rp02: list[BreakdownCandidateOut] = []
    best02: tuple[BreakdownCandidateOut, svc.Simulation] | None = None
    unavailable02 = None
    if not lines:
        unavailable02 = f"Aucun produit à bord connu du camion {broken.plate} : rien à transborder."
    else:
        for item in resources.trucks:
            if item.truck.id == trip.truck_id:
                continue
            option = _candidate(item, seqs)
            if item.block_reason:
                option.reasons = [ReasonOut(rule_code="RM-04", message=item.block_reason)]
                rp02.append(option)
                continue
            evaluation = await evaluate_transfer(
                session,
                ctx,
                plan,
                trip,
                item.truck,
                lines,
                (where.lat, where.lon),
                event_s,
                occurred,
                positions=lab.positions,
            )
            mapped = evaluation.matching.mapping
            option.compartment_map = {str(k): str(v) for k, v in mapped.items()}
            option.transferable_l = round(
                sum(float(x.volume_l) for x in lines if x.compartment_id in mapped), 2
            )
            option.arrival_at = mapping.to_utc(plan.day, evaluation.arrival.arrival_s, tz_name)
            if evaluation.arrival.busy_until_s is not None:
                option.busy_until = mapping.to_utc(plan.day, evaluation.arrival.busy_until_s, tz_name)
            reasons = svc._reasons(evaluation.first.of(svc.TRUCK_CODES))
            if evaluation.gap:
                products = await _product_codes(session, evaluation.gap)
                reasons.append(
                    ReasonOut(
                        rule_code="RM-05",
                        message="Compartiments compatibles insuffisants : il manque "
                        + ", ".join(
                            f"{journal.fmt_l(v)} de {products.get(p, '?')}" for p, v in evaluation.gap.items()
                        )
                        + ".",
                    )
                )
            option.reasons = reasons
            option.eligible = not reasons
            if evaluation.simulation is not None:
                option.suggested_driver_id = uuid.UUID(evaluation.simulation.target.driver_id)
                option.suggested_driver_name = next(
                    (
                        d.driver.full_name
                        for d in resources.drivers
                        if d.driver.id == option.suggested_driver_id
                    ),
                    None,
                )
            option.driver_required = option.eligible and evaluation.simulation is None
            if option.eligible and evaluation.simulation is not None:
                if best02 is None or (option.arrival_at, option.plate) < (
                    best02[0].arrival_at,
                    best02[0].plate,
                ):
                    best02 = (option, evaluation.simulation)
            rp02.append(option)
        rp02 = _sort(rp02)
        if best02 is None:
            unavailable02 = (
                "Aucun camion de remplacement n'a de compartiments compatibles (RM-05, RM-06, RM-07) et de "
                "chauffeur pour reprendre les arrêts sans passer au dépôt."
            )
    if best02 is not None:
        cand = best02[0]
        summary02 = (
            f"Le camion {cand.plate} rejoint le lieu de la panne vers "
            f"{format_local_hm(cand.arrival_at, tz_name)}, reçoit {journal.fmt_l(cand.transferable_l)} "
            f"(transbordement {ctx.problem.params.transfer_time_min} min) et livre les {len(pending)} "
            "arrêt(s) restant(s) sans passer au dépôt."
        )
    else:
        summary02 = unavailable02
    opt02 = BreakdownOptionOut(
        option=BreakdownOption.TRANSFER_ON_SITE,
        rule_code="RP-02",
        label=LABELS[BreakdownOption.TRANSFER_ON_SITE],
        available=best02 is not None,
        reason_unavailable=unavailable02 if best02 is None else None,
        replacement_truck_candidates=rp02,
        affected_stops=_affected(pending, codes, best02[1] if best02 else None, plan, tz_name),
        on_board=[
            lab.item(
                line,
                to_truck_id=best02[0].truck_id
                if best02 and str(line.compartment_id) in best02[0].compartment_map
                else None,
                to_compartment_id=(
                    uuid.UUID(best02[0].compartment_map[str(line.compartment_id)])
                    if best02 and str(line.compartment_id) in best02[0].compartment_map
                    else None
                ),
                fate=FATES[BreakdownOption.TRANSFER_ON_SITE]
                if best02 and str(line.compartment_id) in best02[0].compartment_map
                else FATES[BreakdownOption.RELOAD_AT_DEPOT],
            )
            for line in lines
        ],
        violations=new_violations(ctx, best02[1].violations) if best02 else [],
        summary=summary02,
    )

    # RP-03 — dépannage sur place
    delay = repair_delay_min or 0
    sim03 = simulate_repair(
        ctx,
        str(trip.id),
        event_s + delay * 60,
        (where.lat, where.lon),
        _loads(lines)
        or [
            CompartmentLoadD(str(x.compartment_id), str(x.product_id), float(x.planned_l))
            for x in trip.compartment_loads
        ],
    )
    v03 = new_violations(ctx, sim03.violations)
    resume = occurred + timedelta(minutes=delay)
    opt03 = BreakdownOptionOut(
        option=BreakdownOption.REPAIR_ON_SITE,
        rule_code="RP-03",
        label=LABELS[BreakdownOption.REPAIR_ON_SITE],
        available=True,
        affected_stops=_affected(pending, codes, sim03, plan, tz_name),
        on_board=fate(BreakdownOption.REPAIR_ON_SITE),
        violations=v03,
        summary=(
            f"Le camion {broken.plate} est réparé sur place"
            + (f" en {delay} min" if repair_delay_min is not None else " (délai de dépannage à saisir)")
            + f" ; la tournée {trip.seq} reprend vers {format_local_hm(resume, tz_name)} pour {len(pending)} "
            "arrêt(s), le produit reste à bord"
            + (
                f" ; {sum(1 for v in v03 if v.severity == Severity.BLOCKING)} violation(s) bloquante(s) "
                "à corriger."
                if any(v.severity == Severity.BLOCKING for v in v03)
                else "."
            )
        ),
    )

    # RP-04 — perte
    sim04 = simulate_loss(ctx, str(trip.id))
    order_count = len({d.order_id for s in pending for d in s.deliveries})
    opt04 = BreakdownOptionOut(
        option=BreakdownOption.LOSS,
        rule_code="RP-04",
        label=LABELS[BreakdownOption.LOSS],
        available=True,
        affected_stops=_affected(pending, codes, None, plan, tz_name),
        on_board=fate(BreakdownOption.LOSS),
        violations=new_violations(ctx, sim04.violations),
        summary=(
            f"Le produit à bord ({journal.fmt_l(on_board_l)}) est déclaré perdu (motif obligatoire) ; "
            f"{len(pending)} arrêt(s) non livré(s) et {order_count} commande(s) reviennent à replanifier."
        ),
    )
    return BreakdownOptionsOut(
        trip=brief,
        occurred_at=occurred,
        location=where,
        on_board=on_board_items,
        options=[opt01, opt02, opt03, opt04],
    )
