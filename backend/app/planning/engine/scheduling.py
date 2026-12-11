"""Horaires finaux des tournées calculées — toujours via `timing.schedule_trip` (source unique).

Le moteur ne choisit que l'heure d'arrivée au dépôt (`start_s`) : au plus tôt pour rentrer au plus
tôt, puis retardée tant que le retour ne bouge pas, afin de ne pas faire attendre le camion devant
une station fermée (durée de service minimale, RM-11).
"""

from __future__ import annotations

from dataclasses import replace

from app.core.enums import UnservedReason
from app.planning.domain import DAY_S, PlanningProblem, TripD
from app.planning.engine.compartments import remaining_on_board
from app.planning.engine.context import Context
from app.planning.timing import (
    departure_point,
    lateness_s,
    leg,
    location_node_id,
    schedule_trip,
    stop_windows,
)


def trip_problem(ctx: Context, trip: TripD) -> PlanningProblem:
    """Vue réduite du problème (stations et commandes de la tournée) : mêmes résultats, calcul plus rapide."""
    station_ids = {stop.station_id for stop in trip.stops}
    order_ids = {d.order_id for stop in trip.stops for d in stop.deliveries}
    return replace(
        ctx.problem,
        stations=[ctx.stations[s] for s in station_ids],
        orders=[ctx.orders[o] for o in order_ids if o in ctx.orders],
        depots=[ctx.depots[trip.depot_id]],
        locked_trips=[],
    )


def _in_windows(value: int, windows) -> bool:
    return any(start <= value <= end for start, end in windows)


def _waiting_s(ctx: Context, problem: PlanningProblem, trip: TripD) -> int:
    """Attente cumulée devant les stations (arrivée avant l'ouverture)."""
    total, clock, previous = 0, trip.depart_s, departure_point(trip)
    for stop in trip.stops:
        total += stop.arrival_s - (clock + leg(problem, ctx.matrix, previous, stop.station_id)[1])
        clock, previous = stop.departure_s, stop.station_id
    return total


def start_windows(ctx: Context, trip: TripD) -> list[tuple[int, int]]:
    """Créneaux admissibles de `start_s` : horaires du dépôt pour une tournée qui y arrive pour charger
    (MVP) ; à partir du début de journée sinon (départ hors dépôt ou sans chargement)."""
    if trip.loads_at_depot and trip.start_location is None:
        return ctx.depot_start_windows(trip.depot_id)
    return [(ctx.params.day_start_s, DAY_S + ctx.params.max_service_s)]


def prepare_day(ctx: Context, trips: list[TripD]) -> list[TripD]:
    """Produit à bord, point de départ et plan de chargement des tournées calculées d'un camion, dans
    l'ordre chronologique (RJ-03). Renvoie les tournées dont le complément ne tient pas dans les
    compartiments vides.

    La première tournée part avec tout le produit à bord du camion, depuis sa position connue ; chaque
    tournée suivante part avec ce que la précédente n'a pas livré. Une tournée entièrement servie par le
    produit à bord ne charge pas (`loads_at_depot = False`, ni attente ni chargement au dépôt) ; sinon
    elle charge le complément dans les compartiments vides. Sans produit à bord : comportement MVP."""
    failures: list[TripD] = []
    if not trips:
        return failures
    truck_id = trips[0].truck_id
    on_board = list(ctx.carried.get(truck_id, [])) if truck_id in ctx.delivers_on_board else []
    position = ctx.problem.truck_positions.get(truck_id)
    for index, trip in enumerate(trips):
        trip.on_board = on_board
        trip.loads = []
        loads = ctx.trip_loads(trip)
        if loads is None:
            failures.append(trip)
            loads = []
        trip.loads = loads
        trip.loads_at_depot = not on_board or bool(loads)
        trip.start_location = None
        if index == 0 and position is not None and truck_id in ctx.delivers_on_board:
            depot = ctx.depots[trip.depot_id]
            if location_node_id(*position) != location_node_id(depot.lat, depot.lon):
                trip.start_location = (float(position[0]), float(position[1]))
        on_board = remaining_on_board(on_board, trip.volumes_by_product()) if on_board else []
    return failures


def _shift_to_next_window(problem: PlanningProblem, trip: TripD, tolerance_s: int) -> int | None:
    """Décalage du départ qui amène le premier arrêt « en retard toléré » dans sa plage suivante."""
    for stop in trip.stops:
        windows = stop_windows(problem, stop)
        if lateness_s(stop.arrival_s, windows) <= 0:
            continue
        missed = max((w for w in windows if w[1] < stop.arrival_s), key=lambda w: w[1], default=None)
        if missed is None or not any(start > stop.arrival_s for start, _ in windows):
            return None
        return missed[1] + tolerance_s + 1 - stop.arrival_s
    return None


def schedule_packed(ctx: Context, trip: TripD, min_start_s: int) -> TripD:
    """Planifie `trip` au plus tôt à partir de `min_start_s`, puis retarde l'arrivée au dépôt tant
    que l'heure de retour reste la même."""
    problem = trip_problem(ctx, trip)
    matrix = ctx.matrix
    schedule_trip(trip, problem, matrix, start_s=min_start_s)
    # `timing` sert un arrêt atteint juste après la fermeture (tolérance RM-10) au lieu d'attendre la
    # plage suivante de la station : on décale alors le départ pour arriver dans cette plage suivante.
    tolerance_s = ctx.params.window_tolerance_min * 60
    for _ in range(sum(len(stop_windows(problem, stop)) for stop in trip.stops)):
        shift = _shift_to_next_window(problem, trip, tolerance_s)
        if shift is None:
            break
        schedule_trip(trip, problem, matrix, start_s=trip.start_s + shift)
    waiting = _waiting_s(ctx, problem, trip)
    if waiting <= 0:
        return trip
    depot_windows = start_windows(ctx, trip)
    target_return = trip.return_s
    low, high = trip.start_s, trip.start_s + waiting
    while low < high:
        middle = (low + high + 1) // 2
        schedule_trip(trip, problem, matrix, start_s=middle)
        if trip.return_s == target_return and _in_windows(trip.start_s, depot_windows):
            low = max(middle, trip.start_s)
        else:
            high = middle - 1
    schedule_trip(trip, problem, matrix, start_s=low)
    return trip


def trip_issue(ctx: Context, trip: TripD) -> tuple[UnservedReason, int | None] | None:
    """Contrôle d'une tournée planifiée : `None` si faisable, sinon (raison, indice de l'arrêt fautif)."""
    if not _in_windows(trip.start_s, start_windows(ctx, trip)):
        return UnservedReason.TIME_WINDOW, None
    if trip.loads_at_depot and trip.start_location is not None:
        # Départ hors dépôt puis chargement : c'est l'arrivée au dépôt qui doit tomber dans ses horaires.
        at_depot = trip.depart_s - ctx.wait_load_s(trip.depot_id)
        if not _in_windows(at_depot, ctx.depot_start_windows(trip.depot_id)):
            return UnservedReason.TIME_WINDOW, None
    problem = trip_problem(ctx, trip)
    for index, stop in enumerate(trip.stops):
        if lateness_s(stop.arrival_s, stop_windows(problem, stop)) > 0:
            return UnservedReason.TIME_WINDOW, index
    if trip.return_s - trip.depart_s > ctx.params.max_service_s:
        return UnservedReason.SERVICE_DURATION, None
    return None


def overlaps(a: TripD, b: TripD) -> bool:
    return a.start_s < b.return_s and b.start_s < a.return_s


def schedule_truck_day(ctx: Context, trips: list[TripD]) -> list[tuple[TripD, UnservedReason, int | None]]:
    """Planifie dans l'ordre les tournées (non verrouillées) d'un même camion, sans chevauchement
    entre elles ni avec les tournées figées du camion ou de son chauffeur prévu (RM-02), et renvoie
    les tournées infaisables."""
    issues: list[tuple[TripD, UnservedReason, int | None]] = []
    if not trips:
        return issues
    for trip in prepare_day(ctx, trips):
        issues.append((trip, UnservedReason.COMPARTMENT, None))
    locked = sorted(ctx.busy_trips(trips[0].truck_id), key=lambda t: t.start_s)
    min_start = ctx.params.day_start_s
    for trip in trips:
        schedule_packed(ctx, trip, min_start)
        for _ in range(len(locked)):
            clash = next((other for other in locked if overlaps(trip, other)), None)
            if clash is None:
                break
            schedule_packed(ctx, trip, clash.return_s)
        issue = trip_issue(ctx, trip)
        if issue is None and any(overlaps(trip, other) for other in locked):
            issue = (UnservedReason.TIME_WINDOW, None)
        if issue is not None:
            issues.append((trip, issue[0], issue[1]))
        min_start = max(min_start, trip.return_s)
    return issues
