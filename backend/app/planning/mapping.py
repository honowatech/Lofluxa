"""Conversion base ↔ domaine du moteur (lot L5).

- base → domaine : `assemble_problem` (problème du jour J), `trip_to_domain` (tournée persistée) ;
- domaine → base : `new_trip_row`, `apply_trip_schedule` ;
- matrice : `build_plan_matrix` (OSRM + cache `distance_cache`, repli haversine côté moteur).

RM-20 : le domaine raisonne en secondes depuis minuit local du jour J, la base stocke de l'UTC.
La conversion se fait ici, et nulle part ailleurs dans le service de plans.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.availability import service as availability_service
from app.core.config import get_config
from app.core.enums import PlanKind, PlanStatus, StopStatus, TripStatus
from app.core.geo import latlon, point
from app.core.time import hm_to_seconds, opening_windows, seconds_to_utc, utc_to_seconds
from app.orders.models import Order
from app.planning.distance_cache import DbDistanceCache
from app.planning.domain import (
    DAY_S,
    CompartmentD,
    CompartmentLoadD,
    DeliveryD,
    DepotD,
    DriverD,
    Matrix,
    OrderD,
    Params,
    PlanningProblem,
    ProductD,
    StationD,
    StopD,
    TripD,
    TruckD,
)
from app.planning.engine import distance_matrix
from app.planning.models import Plan, Stop, StopDelivery, Trip, TripCompartmentLoad
from app.planning.violations.rules import LOADED_TRIP_STATUSES
from app.referentials.models import Depot, Driver, Product, Station, Truck
from app.stock import service as stock_service

# --------------------------------------------------------------------------- temps (RM-20)


def to_utc(day: date, seconds: int, tz_name: str) -> datetime:
    """Secondes depuis minuit local du jour J → horodatage UTC à stocker."""
    return seconds_to_utc(day, seconds, tz_name)


def to_seconds(day: date, moment: datetime | None, tz_name: str) -> int:
    """Horodatage UTC stocké → secondes depuis minuit local du jour J (0 si non renseigné)."""
    if moment is None:
        return 0
    return utc_to_seconds(day, moment, tz_name)


def liters(value: float) -> Decimal:
    return Decimal(str(round(float(value), 2)))


# --------------------------------------------------------------------------- base → domaine


def product_to_domain(row: Product) -> ProductD:
    return ProductD(id=str(row.id), code=row.code, label=row.label)


def depot_to_domain(row: Depot, day: date) -> DepotD:
    lat, lon = latlon(row.location)
    return DepotD(
        id=str(row.id),
        code=row.code,
        lat=lat,
        lon=lon,
        windows=opening_windows(row.opening_hours, day),
        avg_wait_min=row.avg_wait_min,
        max_loadings_per_truck_day=row.max_loadings_per_truck_day,
        name=row.name,
    )


def station_to_domain(row: Station, day: date) -> StationD:
    lat, lon = latlon(row.location)
    return StationD(
        id=str(row.id),
        code=row.code,
        lat=lat,
        lon=lon,
        windows=opening_windows(row.opening_hours, day),
        max_truck_size=row.max_truck_size,
        unload_time_min=row.unload_time_min,
        name=row.name,
    )


def truck_to_domain(row: Truck, available_today: bool = True) -> TruckD:
    compartments = tuple(
        CompartmentD(
            id=str(c.id),
            position=c.position,
            capacity_l=float(c.capacity_l),
            allowed_product_ids=(
                None if c.allowed_product_ids is None else frozenset(str(p) for p in c.allowed_product_ids)
            ),
        )
        for c in sorted(row.compartments, key=lambda c: c.position)
    )
    return TruckD(
        id=str(row.id),
        plate=row.plate,
        size=row.size,
        compartments=compartments,
        carrier_id=str(row.carrier_id) if row.carrier_id else None,
        avg_speed_kmh=float(row.avg_speed_kmh) if row.avg_speed_kmh is not None else None,
        status=row.status,
        available_today=available_today,
    )


def driver_to_domain(row: Driver, available_today: bool = True) -> DriverD:
    return DriverD(
        id=str(row.id),
        full_name=row.full_name,
        carrier_id=str(row.carrier_id) if row.carrier_id else None,
        license_expiry=row.license_expiry,
        hazmat_cert=row.hazmat_cert,
        hazmat_expiry=row.hazmat_expiry,
        status=str(row.status.value if hasattr(row.status, "value") else row.status),
        available_today=available_today,
        default_truck_id=str(row.default_truck_id) if row.default_truck_id else None,
    )


def order_to_domain(row: Order, requested_l: float | None = None) -> OrderD:
    window = None
    if row.window_start is not None or row.window_end is not None:
        start = hm_to_seconds(row.window_start) if row.window_start is not None else 0
        end = hm_to_seconds(row.window_end) if row.window_end is not None else DAY_S
        window = (start, end)
    return OrderD(
        id=str(row.id),
        station_id=str(row.station_id),
        product_id=str(row.product_id),
        requested_l=float(row.requested_l) if requested_l is None else requested_l,
        priority=row.priority,
        window=window,
    )


def trip_to_domain(row: Trip, day: date, tz_name: str) -> TripD:
    """Tournée persistée → domaine (`ref` = identifiants en base)."""
    stops = [
        StopD(
            seq=stop.seq,
            station_id=str(stop.station_id),
            arrival_s=to_seconds(day, stop.planned_arrival_at, tz_name),
            departure_s=to_seconds(day, stop.planned_departure_at, tz_name),
            distance_from_prev_m=stop.distance_from_prev_m,
            deliveries=[
                DeliveryD(
                    order_id=str(d.order_id), product_id=str(d.product_id), planned_l=float(d.planned_l)
                )
                for d in stop.deliveries
            ],
            status=str(StopStatus(stop.status).value),
            ref=str(stop.id),
        )
        for stop in sorted(row.stops, key=lambda s: s.seq)
    ]
    departure = departure_to_domain(row)
    # Addendum V2 (lot V4) : tournée partie du lieu d'une panne (RP-02, RP-03). Seuls les arrêts restants
    # sont replanifiés à partir de ce lieu ; les arrêts réalisés gardent leurs heures et leurs réalisés.
    if departure["start_location"] is not None and not departure["loads_at_depot"]:
        stops = [s for s in stops if s.status == StopStatus.PENDING.value]
    loads = [
        CompartmentLoadD(
            compartment_id=str(load.compartment_id),
            product_id=str(load.product_id),
            planned_l=float(load.planned_l),
        )
        for load in row.compartment_loads
    ]
    # Tournée sans chargement au dépôt (RP-02, RP-03, RJ-03) : le produit à bord au départ est porté par
    # la colonne `on_board` ; à défaut, ses lignes de chargement le décrivent (pannes, lot V4).
    if not departure["loads_at_depot"]:
        if not departure["on_board"]:
            departure["on_board"] = loads
        loads = []
    return TripD(
        seq=row.seq,
        truck_id=str(row.truck_id),
        depot_id=str(row.depot_id),
        driver_id=str(row.driver_id) if row.driver_id else None,
        start_s=to_seconds(day, row.planned_start_at, tz_name),
        depart_s=to_seconds(day, row.planned_depart_at, tz_name),
        return_s=to_seconds(day, row.planned_return_at, tz_name),
        distance_m=row.distance_m,
        duration_s=row.duration_s,
        stops=stops,
        loads=loads,
        locked=row.locked,
        ref=str(row.id),
        **departure,
        # RM-08 V2 (lot V2 Règles) : une tournée chargée ne prend plus rien au stock déplaçable.
        loaded=TripStatus(row.status) in LOADED_TRIP_STATUSES,
    )


# --------------------------------------------------------------------------- départ et produit à bord (V2)


def departure_to_domain(row: Trip) -> dict:
    """Champs « addendum V2 » d'une tournée persistée : point de départ hors dépôt, chargement au
    dépôt, transbordement au départ, produit déjà à bord (RP-02, RP-03, RJ-03)."""
    return {
        "start_location": latlon(row.start_location),
        "loads_at_depot": row.loads_at_depot is not False,
        "transfer_at_start": bool(row.transfer_at_start),
        "on_board": [
            CompartmentLoadD(
                compartment_id=str(x["compartment_id"]),
                product_id=str(x["product_id"]),
                planned_l=float(x["planned_l"]),
            )
            for x in row.on_board or []
        ],
    }


def on_board_json(trip: TripD) -> list[dict] | None:
    if not trip.on_board:
        return None
    return [
        {"compartment_id": x.compartment_id, "product_id": x.product_id, "planned_l": round(x.planned_l, 2)}
        for x in trip.on_board
    ]


def apply_departure(row: Trip, trip: TripD) -> None:
    """Reporte sur la tournée persistée ses champs « addendum V2 », seulement s'ils changent (audit)."""
    if latlon(row.start_location) != trip.start_location:
        row.start_location = None if trip.start_location is None else point(*trip.start_location)
    if row.loads_at_depot is not trip.loads_at_depot:
        row.loads_at_depot = trip.loads_at_depot
    if row.transfer_at_start is not trip.transfer_at_start:
        row.transfer_at_start = trip.transfer_at_start
    wanted = on_board_json(trip)
    if (row.on_board or None) != wanted:
        row.on_board = wanted


# --------------------------------------------------------------------------- domaine → base


def new_trip_row(trip: TripD, day: date, tz_name: str, *, seq: int | None = None) -> Trip:
    """Crée la tournée (arrêts, livraisons, chargement) à partir du domaine. À rattacher à un plan."""
    row = Trip(
        seq=trip.seq if seq is None else seq,
        truck_id=uuid.UUID(trip.truck_id),
        driver_id=uuid.UUID(trip.driver_id) if trip.driver_id else None,
        depot_id=uuid.UUID(trip.depot_id),
        planned_start_at=to_utc(day, trip.start_s, tz_name),
        planned_depart_at=to_utc(day, trip.depart_s, tz_name),
        planned_return_at=to_utc(day, trip.return_s, tz_name),
        distance_m=int(trip.distance_m),
        duration_s=int(trip.duration_s),
        locked=trip.locked,
        start_location=None if trip.start_location is None else point(*trip.start_location),
        loads_at_depot=trip.loads_at_depot,
        transfer_at_start=trip.transfer_at_start,
        on_board=on_board_json(trip),
    )
    for index, stop in enumerate(trip.stops, start=1):
        stop_row = Stop(
            seq=index,
            station_id=uuid.UUID(stop.station_id),
            planned_arrival_at=to_utc(day, stop.arrival_s, tz_name),
            planned_departure_at=to_utc(day, stop.departure_s, tz_name),
            distance_from_prev_m=int(stop.distance_from_prev_m),
            status=StopStatus(stop.status),
        )
        for delivery in stop.deliveries:
            stop_row.deliveries.append(
                StopDelivery(
                    order_id=uuid.UUID(delivery.order_id),
                    product_id=uuid.UUID(delivery.product_id),
                    planned_l=liters(delivery.planned_l),
                )
            )
        row.stops.append(stop_row)
    for load in trip.loads if trip.loads_at_depot else trip.on_board:
        row.compartment_loads.append(_load_row(load))
    return row


def _load_row(load: CompartmentLoadD) -> TripCompartmentLoad:
    return TripCompartmentLoad(
        compartment_id=uuid.UUID(load.compartment_id),
        product_id=uuid.UUID(load.product_id),
        planned_l=liters(load.planned_l),
    )


def apply_trip_schedule(row: Trip, trip: TripD, day: date, tz_name: str) -> None:
    """Reporte sur la tournée persistée les horaires, distances et le plan de chargement du domaine.

    Les arrêts sont appariés par `StopD.ref`. Seules les valeurs réellement différentes sont
    écrites (pas de bruit dans le journal d'audit)."""
    row.planned_start_at = to_utc(day, trip.start_s, tz_name)
    row.planned_depart_at = to_utc(day, trip.depart_s, tz_name)
    row.planned_return_at = to_utc(day, trip.return_s, tz_name)
    row.distance_m = int(trip.distance_m)
    row.duration_s = int(trip.duration_s)
    apply_departure(row, trip)
    stops_by_id = {str(s.id): s for s in row.stops}
    # Tournée partie du lieu d'une panne (lot V4) : le domaine ne porte que les arrêts restants, numérotés
    # à la suite des arrêts réalisés.
    restarted = trip.start_location is not None and not trip.loads_at_depot
    offset = sum(1 for s in row.stops if s.status != StopStatus.PENDING) if restarted else 0
    for stop in trip.stops:
        stop_row = stops_by_id[stop.ref]
        stop_row.seq = stop.seq + offset
        stop_row.planned_arrival_at = to_utc(day, stop.arrival_s, tz_name)
        stop_row.planned_departure_at = to_utc(day, stop.departure_s, tz_name)
        stop_row.distance_from_prev_m = int(stop.distance_from_prev_m)

    current = sorted(
        (str(x.compartment_id), str(x.product_id), liters(x.planned_l)) for x in row.compartment_loads
    )
    # Sans chargement au dépôt (lot V4) : on conserve la répartition du produit à bord.
    kept = trip.loads if trip.loads_at_depot else trip.on_board
    wanted = sorted((x.compartment_id, x.product_id, liters(x.planned_l)) for x in kept)
    if current != wanted:
        row.compartment_loads.clear()
        for load in kept:
            row.compartment_loads.append(_load_row(load))


# --------------------------------------------------------------------------- problème du jour


# Volume qu'une livraison retire du « reste à planifier » de sa commande : le volume réellement
# livré une fois l'arrêt livré (il peut être inférieur au planifié), sinon le volume planifié.
_ENGAGED_L = case(
    (
        (Stop.status == StopStatus.DELIVERED) & StopDelivery.actual_l.is_not(None),
        func.least(StopDelivery.actual_l, StopDelivery.planned_l),
    ),
    else_=StopDelivery.planned_l,
)


async def planned_elsewhere(
    session: AsyncSession,
    order_ids: Iterable[uuid.UUID],
    *,
    exclude_root_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, float]:
    """Volume déjà planifié par commande dans les plans `published` (RM-16, reliquat), hors arrêts
    sautés (`skipped`). Pour un arrêt livré, c'est le volume réellement livré qui compte : ce qui
    n'a pas été livré redevient à planifier.

    `exclude_root_id` : lignée de versions à ignorer (le plan en cours de modification)."""
    ids = list(order_ids)
    if not ids:
        return {}
    stmt = (
        select(StopDelivery.order_id, func.sum(_ENGAGED_L))
        .join(Stop, Stop.id == StopDelivery.stop_id)
        .join(Trip, Trip.id == Stop.trip_id)
        .join(Plan, Plan.id == Trip.plan_id)
        .where(
            StopDelivery.order_id.in_(ids),
            Plan.status == PlanStatus.PUBLISHED,
            Plan.kind == PlanKind.COMPUTED,
            # Un arrêt sauté ne livre rien : sa commande reste entièrement à planifier.
            Stop.status != StopStatus.SKIPPED,
        )
        .group_by(StopDelivery.order_id)
    )
    if exclude_root_id is not None:
        stmt = stmt.where(func.coalesce(Plan.root_plan_id, Plan.id) != exclude_root_id)
    return {order_id: float(total) for order_id, total in (await session.execute(stmt)).all()}


async def committed_depot_volumes(
    session: AsyncSession, day: date, *, exclude_root_id: uuid.UUID | None = None
) -> dict[tuple[str, str], float]:
    """Volume déjà engagé par (dépôt, produit) dans les plans `published` calculés du jour J
    (RM-08 : le stock saisi vaut pour tous les plans du jour). Les arrêts sautés comptent : le
    produit a quitté le dépôt. `exclude_root_id` : lignée à ignorer (le plan en cours de contrôle)."""
    stmt = (
        select(Trip.depot_id, StopDelivery.product_id, func.sum(StopDelivery.planned_l))
        .join(Stop, Stop.trip_id == Trip.id)
        .join(StopDelivery, StopDelivery.stop_id == Stop.id)
        .join(Plan, Plan.id == Trip.plan_id)
        .where(Plan.day == day, Plan.status == PlanStatus.PUBLISHED, Plan.kind == PlanKind.COMPUTED)
        .group_by(Trip.depot_id, StopDelivery.product_id)
    )
    if exclude_root_id is not None:
        stmt = stmt.where(func.coalesce(Plan.root_plan_id, Plan.id) != exclude_root_id)
    return {(str(d), str(p)): float(total) for d, p, total in (await session.execute(stmt)).all()}


FOREIGN_SEQ_BASE = 9000  # numéros réservés aux tournées des autres plans publiés du jour


@dataclass
class ForeignTrips:
    """Tournées des **autres plans publiés calculés du jour** (hors lignée du plan contrôlé).

    Elles occupent camions et chauffeurs (RM-02), comptent dans les chargements du jour (RM-14) et
    dans la durée de service des chauffeurs (RM-11). Vues du moteur et des règles, ce sont des
    tournées figées d'un autre plan : présentes pour les cumuls, jamais réécrites, jamais
    rattachées au plan courant. Elles sont transmises sans livraisons ni plan de chargement : leurs
    volumes sont déjà retirés du stock dépôt (déplaçable projeté V2, `projected_depot_stocks` ; à
    défaut `committed_depot_volumes`) et du reliquat des commandes (`planned_elsewhere`) — jamais
    une seconde fois par le moteur ou les règles."""

    trips: list[TripD] = field(default_factory=list)
    labels: dict[int, str] = field(default_factory=dict)  # seq réservé → « 2 du plan publié (version 3) »
    rows: list[Trip] = field(default_factory=list)

    @property
    def seqs(self) -> set[int]:
        return {t.seq for t in self.trips}

    @property
    def refs(self) -> set[str]:
        return {t.ref for t in self.trips if t.ref}


async def foreign_trips(
    session: AsyncSession, day: date, tz_name: str, *, exclude_root_id: uuid.UUID | None = None
) -> ForeignTrips:
    stmt = (
        select(Trip, Plan.version)
        .join(Plan, Plan.id == Trip.plan_id)
        .where(Plan.day == day, Plan.status == PlanStatus.PUBLISHED, Plan.kind == PlanKind.COMPUTED)
        .options(selectinload(Trip.stops))
        .order_by(Plan.id, Trip.seq, Trip.id)
    )
    if exclude_root_id is not None:
        stmt = stmt.where(func.coalesce(Plan.root_plan_id, Plan.id) != exclude_root_id)
    found = ForeignTrips()
    for index, (row, version) in enumerate((await session.execute(stmt)).all(), start=1):
        seq = FOREIGN_SEQ_BASE + index
        found.rows.append(row)
        found.labels[seq] = f"{row.seq} du plan publié (version {version})"
        found.trips.append(
            TripD(
                seq=seq,
                truck_id=str(row.truck_id),
                depot_id=str(row.depot_id),
                driver_id=str(row.driver_id) if row.driver_id else None,
                start_s=to_seconds(day, row.planned_start_at, tz_name),
                depart_s=to_seconds(day, row.planned_depart_at, tz_name),
                return_s=to_seconds(day, row.planned_return_at, tz_name),
                distance_m=row.distance_m,
                duration_s=row.duration_s,
                stops=[
                    StopD(
                        seq=stop.seq,
                        station_id=str(stop.station_id),
                        arrival_s=to_seconds(day, stop.planned_arrival_at, tz_name),
                        departure_s=to_seconds(day, stop.planned_departure_at, tz_name),
                        distance_from_prev_m=stop.distance_from_prev_m,
                        status=str(StopStatus(stop.status).value),
                        ref=str(stop.id),
                    )
                    for stop in sorted(row.stops, key=lambda x: x.seq)
                ],
                locked=True,
                ref=str(row.id),
                # Une tournée sans chargement ne compte pas dans RM-14 ; son départ fixe ses horaires.
                start_location=latlon(row.start_location),
                loads_at_depot=row.loads_at_depot is not False,
                transfer_at_start=bool(row.transfer_at_start),
            )
        )
    return found


def without_skipped(trips: list[TripD]) -> list[TripD]:
    """Retire (en place) les livraisons des arrêts sautés : vu des règles et du moteur, un arrêt
    sauté ne livre rien — sa commande reste à servir. L'arrêt lui-même reste dans la tournée."""
    for trip in trips:
        for stop in trip.stops:
            if stop.status == StopStatus.SKIPPED.value:
                stop.deliveries = []
    return trips


async def assemble_problem(
    session: AsyncSession,
    day: date,
    params: Params,
    orders: list[Order],
    *,
    requested: dict[uuid.UUID, float] | None = None,
    plan: Plan | None = None,
    extra_depot_ids: Iterable[uuid.UUID] = (),
    extra_truck_ids: Iterable[uuid.UUID] = (),
    extra_driver_ids: Iterable[uuid.UUID] = (),
    net_of_published: bool = False,
    exclude_root_id: uuid.UUID | None = None,
    foreign: ForeignTrips | None = None,
) -> PlanningProblem:
    """Assemble le problème du jour J : commandes données, toutes les ressources (avec statut et
    disponibilité du jour), affectation du jour, stock dépôt courant, fenêtres du jour.

    `net_of_published` : le stock dépôt est diminué des volumes des plans publiés calculés du jour
    (hors lignée `exclude_root_id`) — pour un calcul ou le contrôle d'un plan calculé, pas pour un rejeu.

    `plan` : les ressources, dépôts et stations qu'il référence sont inclus même s'ils ont été
    supprimés ou désactivés depuis (un plan existant doit toujours pouvoir être recontrôlé)."""
    requested = requested or {}
    # Ressources à inclure même désactivées ou supprimées depuis (rejeu, journée de référence).
    extra_trucks: set[uuid.UUID] = set(extra_truck_ids)
    extra_drivers: set[uuid.UUID] = set(extra_driver_ids)
    extra_depots: set[uuid.UUID] = set(extra_depot_ids)
    station_ids: set[uuid.UUID] = {o.station_id for o in orders}
    product_ids: set[uuid.UUID] = {o.product_id for o in orders}
    for trip in foreign.rows if foreign is not None else []:
        # Ressources et lieux des tournées des autres plans publiés du jour (cumuls RM-02/11/14).
        extra_trucks.add(trip.truck_id)
        extra_depots.add(trip.depot_id)
        if trip.driver_id:
            extra_drivers.add(trip.driver_id)
        station_ids.update(stop.station_id for stop in trip.stops)
    if plan is not None:
        for trip in plan.trips:
            extra_trucks.add(trip.truck_id)
            extra_depots.add(trip.depot_id)
            if trip.driver_id:
                extra_drivers.add(trip.driver_id)
            for stop in trip.stops:
                station_ids.add(stop.station_id)
                product_ids.update(d.product_id for d in stop.deliveries)

    products = (
        await session.execute(
            select(Product).where(or_(Product.deleted_at.is_(None), Product.id.in_(product_ids)))
        )
    ).scalars()
    depots = (
        await session.execute(
            select(Depot).where(
                or_((Depot.deleted_at.is_(None)) & (Depot.active.is_(True)), Depot.id.in_(extra_depots))
            )
        )
    ).scalars()
    stations = (await session.execute(select(Station).where(Station.id.in_(station_ids)))).scalars()
    # Disponibilité du jour, affectation effective chauffeur ↔ camion et stock courant : module
    # disponibilité (lot L4). S'y ajoutent les ressources supprimées que le plan référence encore.
    resources = await availability_service.load_day_resources(session, day)
    truck_rows = {t.truck.id: (t.truck, t.available_today) for t in resources.trucks}
    driver_rows = {d.driver.id: (d.driver, d.available_today) for d in resources.drivers}
    missing_trucks = extra_trucks - set(truck_rows)
    if missing_trucks:
        for truck in (await session.execute(select(Truck).where(Truck.id.in_(missing_trucks)))).scalars():
            truck_rows[truck.id] = (truck, True)
    missing_drivers = extra_drivers - set(driver_rows)
    if missing_drivers:
        for driver in (await session.execute(select(Driver).where(Driver.id.in_(missing_drivers)))).scalars():
            driver_rows[driver.id] = (driver, True)
    driver_by_truck = {str(truck_id): str(driver_id) for driver_id, truck_id in resources.assignments.items()}
    products = list(products)
    depots_d = sorted((depot_to_domain(d, day) for d in depots), key=lambda d: d.code)
    stocks: dict[tuple[str, str], float] | None = None
    on_board: dict[str, list[CompartmentLoadD]] = {}
    positions: dict[str, tuple[float, float]] = {}
    if net_of_published:
        # Addendum V2 (RS-09) : déplaçable projeté, qui tient déjà compte des chargements prévus des
        # autres plans publiés — rien n'est plus déduit ici (ni par le moteur pour leurs tournées).
        stocks = await projected_depot_stocks(
            session, day, params, depots_d, [str(p.id) for p in products], exclude_root_id=exclude_root_id
        )
        on_board, positions = await on_board_inputs(session, day, params)
    else:
        # Rejeu : stock saisi du jour, sans projection (comportement MVP).
        current = await availability_service.current_depot_stocks(session, day)
        stocks = {(str(d), str(p)): float(row.available_l) for (d, p), row in current.items()}

    return PlanningProblem(
        day=day,
        products=sorted((product_to_domain(p) for p in products), key=lambda p: p.code),
        depots=depots_d,
        stations=sorted((station_to_domain(s, day) for s in stations), key=lambda s: s.code),
        trucks=sorted((truck_to_domain(t, ok) for t, ok in truck_rows.values()), key=lambda t: t.plate),
        drivers=sorted(
            (driver_to_domain(d, ok) for d, ok in driver_rows.values()), key=lambda d: (d.full_name, d.id)
        ),
        orders=[order_to_domain(o, requested.get(o.id)) for o in sorted(orders, key=lambda o: str(o.id))],
        depot_stocks=stocks,
        on_board=on_board,
        truck_positions=positions,
        driver_by_truck=driver_by_truck,
        params=params,
    )


# --------------------------------------------------------------------------- stock (addendum V2)


async def lineage_plan_ids(session: AsyncSession, root_id: uuid.UUID | None) -> set[uuid.UUID]:
    """Identifiants des versions d'une lignée (vide sans lignée : nouveau calcul)."""
    if root_id is None:
        return set()
    rows = await session.execute(select(Plan.id).where(func.coalesce(Plan.root_plan_id, Plan.id) == root_id))
    return set(rows.scalars()) | {root_id}


def first_loading_departure_s(depot: DepotD, params: Params) -> int | None:
    """Départ du premier chargement possible du jour au dépôt : première ouverture à partir du début de
    journée, plus attente et chargement. `None` si le dépôt est fermé ce jour-là."""
    day_start = params.day_start_s
    for start, end in sorted(depot.windows):
        if end >= day_start:
            wait = depot.avg_wait_min if depot.avg_wait_min is not None else params.default_depot_wait_min
            return max(start, day_start) + (wait + params.depot_loading_time_min) * 60
    return None


async def projected_depot_stocks(
    session: AsyncSession,
    day: date,
    params: Params,
    depots: list[DepotD],
    product_ids: list[str],
    *,
    exclude_root_id: uuid.UUID | None = None,
) -> dict[tuple[str, str], float]:
    """Déplaçable projeté disponible pour le plan, par (dépôt, produit) (RS-07, RS-09) :
    `stock.projected_movable(..., exclude_plan_ids={lignée du plan})` au départ du premier chargement
    possible du jour. Prudence : on retient le plus petit de cette valeur et de celle de la fin du jour
    (chargements des autres plans plus tard dans la journée ; réception qui arrive après le premier
    chargement) — question V3-1. Couple absent = stock non renseigné (avertissement RM-08)."""
    lineage = await lineage_plan_ids(session, exclude_root_id)
    tz_name = params.timezone
    stocks: dict[tuple[str, str], float] = {}
    for depot in depots:
        first = first_loading_departure_s(depot, params)
        moments = [to_utc(day, DAY_S, tz_name)]
        if first is not None:
            moments.insert(0, to_utc(day, first, tz_name))
        for product_id in product_ids:
            values = [
                await stock_service.projected_movable(
                    session,
                    uuid.UUID(depot.id),
                    uuid.UUID(product_id),
                    at,
                    exclude_plan_ids=set(lineage),
                )
                for at in moments
            ]
            known = [float(v) for v in values if v is not None]
            if known:
                stocks[(depot.id, product_id)] = max(0.0, min(known))
    return stocks


async def on_board_inputs(
    session: AsyncSession, day: date, params: Params
) -> tuple[dict[str, list[CompartmentLoadD]], dict[str, tuple[float, float]]]:
    """Produit à bord en début de journée, par camion (RJ-03), et position connue de chaque camion
    concerné : le dépôt de la dernière tournée qui a porté le produit (le camion y est rentré), à
    défaut son dépôt d'origine (« dépôt de rattachement », question V3-2)."""
    lines = await stock_service.on_board(session, to_utc(day, params.day_start_s, params.timezone))
    if not lines:
        return {}, {}
    trip_ids = {line.trip_id for line in lines if line.trip_id is not None}
    trip_depots: dict[uuid.UUID, uuid.UUID] = {}
    if trip_ids:
        rows = await session.execute(select(Trip.id, Trip.depot_id).where(Trip.id.in_(trip_ids)))
        trip_depots = dict(rows.all())
    depot_of: dict[str, uuid.UUID] = {}
    on_board: dict[str, list[CompartmentLoadD]] = {}
    for line in sorted(lines, key=lambda x: (str(x.truck_id), str(x.compartment_id))):
        if line.volume_l is None or line.volume_l <= 0:
            continue
        truck_id = str(line.truck_id)
        on_board.setdefault(truck_id, []).append(
            CompartmentLoadD(str(line.compartment_id), str(line.product_id), float(line.volume_l))
        )
        depot_id = trip_depots.get(line.trip_id) if line.trip_id is not None else None
        depot_of.setdefault(truck_id, depot_id or line.origin_depot_id)
    locations = dict(
        (
            await session.execute(
                select(Depot.id, Depot.location).where(Depot.id.in_(set(depot_of.values())))
            )
        ).all()
    )
    positions = {
        truck_id: latlon(locations[depot_id])
        for truck_id, depot_id in depot_of.items()
        if locations.get(depot_id) is not None
    }
    return on_board, positions


# --------------------------------------------------------------------------- matrice


async def build_plan_matrix(session: AsyncSession, problem: PlanningProblem) -> Matrix:
    """Matrice entre tous les nœuds du problème (dépôts, stations, positions connues des camions hors
    dépôt — RJ-03), avec le cache en base.

    L'appel au moteur est déporté dans un fil d'exécution : il peut interroger OSRM (HTTP bloquant)."""
    nodes = [(d.id, d.lat, d.lon) for d in problem.depots] + [(s.id, s.lat, s.lon) for s in problem.stations]
    nodes += distance_matrix.position_nodes(problem)
    cache = DbDistanceCache()
    await cache.preload(session, [distance_matrix.coord_hash(lat, lon) for _, lat, lon in nodes])
    matrix = await asyncio.to_thread(
        distance_matrix.build_matrix,
        nodes,
        problem.params,
        osrm_url=get_config().osrm_url or None,
        cache=cache,
    )
    await cache.flush(session)
    return matrix
