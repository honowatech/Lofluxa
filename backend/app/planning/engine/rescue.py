"""Repêchage des commandes laissées de côté par le solveur ou retirées au contrôle.

Insertion au moindre coût dans une tournée existante ou dans une nouvelle tournée, avec les mêmes
contrôles que le reste du moteur (compartiments, stocks, horaires, chauffeurs). C'est aussi ici que
la livraison partielle (RM-16) est tentée : volume maximal livrable, s'il atteint le seuil paramétré.
"""

from __future__ import annotations

import copy
import math

from app.planning.domain import CompartmentLoadD, DeliveryD, StopD, TripD, TruckD
from app.planning.engine import objective
from app.planning.engine.compartments import on_board_volumes, remaining_on_board
from app.planning.engine.context import Candidate, Context
from app.planning.engine.drivers import assign_drivers
from app.planning.engine.plan_builder import Plan, can_share_stop
from app.planning.engine.scheduling import schedule_truck_day

# Nombre maximal d'insertions essayées par commande (borne technique du temps de calcul).
MAX_TRIES_PER_ORDER = 40


def deliverable_l(
    ctx: Context,
    truck: TruckD,
    depot_id: str,
    volumes: dict[str, float],
    cand: Candidate,
    on_board: list[CompartmentLoadD] | None = None,
) -> float:
    """Volume maximal de la commande livrable par ce camion depuis ce dépôt (0 si sous le seuil RM-16),
    pour une tournée qui part avec `on_board` (produit à bord, RJ-03) et livre déjà `volumes`."""
    on_board = on_board or []
    product_id = cand.order.product_id
    carried = on_board_volumes(on_board).get(product_id, 0.0)
    spare_on_board = max(0.0, carried - volumes.get(product_id, 0.0))
    ceiling = min(cand.volume_l, ctx.stock_left(depot_id, product_id) + spare_on_board)
    if ceiling <= 0 or ceiling + 1e-6 < cand.min_volume_l:
        return 0.0

    def fits(volume: float) -> bool:
        trial = dict(volumes)
        trial[product_id] = trial.get(product_id, 0.0) + volume
        return ctx.fits_trip(truck.id, trial, on_board)

    if fits(ceiling):
        return ceiling
    low, high = math.ceil(cand.min_volume_l), math.floor(ceiling)
    if low > high or not fits(low):
        return 0.0
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return float(low)


def _positions(ctx: Context, trip: TripD, cand: Candidate) -> list[tuple[int, str, int]]:
    """Insertions possibles dans une tournée : (surcoût, type, position)."""
    matrix, params = ctx.matrix, ctx.params
    station_id = cand.order.station_id
    options: list[tuple[int, str, int]] = []
    for index, stop in enumerate(trip.stops):
        if can_share_stop(ctx, stop, cand):
            options.append((0, "merge", index))
    path = [trip.depot_id, *[s.station_id for s in trip.stops], trip.depot_id]
    for index in range(len(trip.stops) + 1):
        before, after = path[index], path[index + 1]
        extra = (
            matrix.distance(before, station_id)
            + matrix.distance(station_id, after)
            - matrix.distance(before, after)
        )
        options.append((objective.arc_cost(extra, params), "stop", index))
    return options


def _try(ctx: Context, plan: Plan, cand: Candidate, option) -> bool:
    volume, _, truck_id, trip_index, kind, position = option
    volume = -volume
    order = cand.order
    day = copy.deepcopy(plan.days.get(truck_id, []))
    delivery = DeliveryD(order.id, order.product_id, volume)
    if kind == "new":
        trip = TripD(seq=0, truck_id=truck_id, depot_id=position)
        trip.stops = [StopD(seq=1, station_id=order.station_id, deliveries=[delivery])]
        day.append(trip)
    elif kind == "merge":
        day[trip_index].stops[int(position)].deliveries.append(delivery)
    else:
        stops = day[trip_index].stops
        stops.insert(int(position), StopD(seq=0, station_id=order.station_id, deliveries=[delivery]))
    if schedule_truck_day(ctx, day):
        return False
    others = [t for other_id, trips in plan.days.items() if other_id != truck_id for t in trips]
    # RM-14 (une tournée sans chargement ne compte pas) et RM-08 (seul le chargement sort du stock),
    # recontrôlés : le produit à bord se répartit autrement entre les tournées du camion.
    for depot_id in {t.depot_id for t in day}:
        loadings = sum(1 for t in day if t.depot_id == depot_id and t.loads_at_depot)
        if loadings > ctx.free_loadings(truck_id, depot_id):
            return False
    if truck_id in ctx.carried and not ctx.stock_ok([*others, *day]):
        return False
    saved = [(t, t.driver_id) for t in others]
    if assign_drivers(ctx.problem, others + day, ctx.problem.locked_trips):
        for trip, driver_id in saved:
            trip.driver_id = driver_id
        return False
    plan.days[truck_id] = day
    ctx.refresh_stock(plan.trips())
    return True


def _place(ctx: Context, plan: Plan, cand: Candidate) -> bool:
    matrix, params = ctx.matrix, ctx.params
    station_id = cand.order.station_id
    options: list[tuple] = []
    for truck_id, day in plan.days.items():
        if truck_id not in cand.truck_ids:
            continue
        truck = ctx.trucks[truck_id]
        for trip_index, trip in enumerate(day):
            volume = deliverable_l(ctx, truck, trip.depot_id, trip.volumes_by_product(), cand, trip.on_board)
            if volume <= 0:
                continue
            for cost, kind, position in _positions(ctx, trip, cand):
                options.append((-volume, cost, truck_id, trip_index, kind, str(position)))
    for truck in ctx.usable_trucks:
        if truck.id not in cand.truck_ids:
            continue
        day = plan.days.get(truck.id, [])
        tied = {t.depot_id for t in day} | {t.depot_id for t in ctx.locked_by_truck.get(truck.id, [])}
        # Produit encore à bord au départ d'une nouvelle tournée, ajoutée en fin de journée (RJ-03).
        if day:
            left = remaining_on_board(day[-1].on_board, day[-1].volumes_by_product())
        else:
            left = list(ctx.carried.get(truck.id, [])) if truck.id in ctx.delivers_on_board else []
        for depot in ctx.problem.depots:
            if tied and depot.id not in tied:
                continue  # un seul dépôt par camion et par jour
            if not ctx.depot_start_windows(depot.id):
                continue
            loadings = sum(1 for t in day if t.depot_id == depot.id and t.loads_at_depot)
            if loadings >= ctx.free_loadings(truck.id, depot.id) and not left:
                continue  # RM-14 (une tournée servie par le produit à bord ne charge pas)
            volume = deliverable_l(ctx, truck, depot.id, {}, cand, left)
            if volume <= 0:
                continue
            distance = matrix.distance(depot.id, station_id) + matrix.distance(station_id, depot.id)
            cost = objective.arc_cost(distance, params) + objective.vehicle_fixed_cost(params)
            options.append((-volume, cost, truck.id, len(day), "new", depot.id))
    options.sort()
    return any(_try(ctx, plan, cand, option) for option in options[:MAX_TRIES_PER_ORDER])


def rescue(ctx: Context, plan: Plan, pending: list[Candidate]) -> list[Candidate]:
    """Tente de servir les commandes en attente (urgentes d'abord) ; renvoie celles qui restent."""
    left: list[Candidate] = []
    for cand in sorted(pending, key=lambda c: not c.urgent):  # tri stable : ordre d'entrée conservé
        if not _place(ctx, plan, cand):
            left.append(cand)
    return left
