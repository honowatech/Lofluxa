"""Calcul des horaires d'une tournée à partir de sa séquence d'arrêts — source unique.

Utilisé par le moteur (horaires finaux d'une solution) ET par l'édition manuelle (F5.2 : toute
modification recalcule immédiatement distances, durées et heures estimées). Les deux chemins
produisent ainsi exactement les mêmes heures pour une même séquence.

Ce module ne juge pas : il calcule. Les dépassements (RM-10, RM-11) sont constatés par
`app.planning.violations.rules`.
"""

from __future__ import annotations

from app.core.geo import haversine_m
from app.planning.domain import Matrix, PlanningProblem, StopD, TripD, Window


def stop_windows(problem: PlanningProblem, stop: StopD) -> tuple[Window, ...]:
    """Fenêtres admissibles d'un arrêt : horaires de la station ∩ fenêtres des commandes livrées."""
    windows = list(problem.station(stop.station_id).windows)
    orders_by_id = {o.id: o for o in problem.orders}
    for delivery in stop.deliveries:
        order = orders_by_id.get(delivery.order_id)
        if order is None or order.window is None:
            continue
        o_start, o_end = order.window
        windows = [(max(s, o_start), min(e, o_end)) for s, e in windows if max(s, o_start) <= min(e, o_end)]
    return tuple(sorted(windows))


def earliest_service_start(arrival_s: int, windows: tuple[Window, ...], tolerance_s: int) -> int:
    """Heure de début de service : on attend l'ouverture si on arrive en avance.

    Si l'arrivée dépasse la fin de toutes les fenêtres (tolérance comprise), on sert à l'arrivée :
    la violation RM-10 sera constatée par les règles.
    """
    for start, end in windows:
        if arrival_s <= end + tolerance_s:
            return max(arrival_s, start)
    return arrival_s


def lateness_s(arrival_s: int, windows: tuple[Window, ...]) -> int:
    """Retard par rapport à la fenêtre la plus favorable (0 si l'arrivée tombe dans une fenêtre).

    Renvoie un grand nombre s'il n'existe aucune fenêtre (station fermée ce jour-là)."""
    if not windows:
        return 10**9
    best = None
    for start, end in windows:
        if start <= arrival_s <= end:
            return 0
        if arrival_s > end:
            late = arrival_s - end
            best = late if best is None else min(best, late)
    return best or 0


Location = tuple[float, float]  # (lat, lon)


def location_node_id(lat: float, lon: float) -> str:
    """Identifiant de nœud d'un point hors dépôt et hors station (lieu de panne, position d'un camion)
    dans la matrice : coordonnées arrondies à 5 décimales (≈ 1 m), comme la clé du cache de distances."""
    return f"pos:{round(lat, 5) + 0.0:.5f},{round(lon, 5) + 0.0:.5f}"


def _coords(problem: PlanningProblem, node_id: str) -> Location:
    for depot in problem.depots:
        if depot.id == node_id:
            return depot.lat, depot.lon
    station = problem.station(node_id)
    return station.lat, station.lon


def leg(problem: PlanningProblem, matrix: Matrix, origin: str | Location, dest_id: str) -> tuple[int, int]:
    """(distance en mètres, durée en secondes) d'un tronçon vers un dépôt ou une station.

    `origin` : identifiant de nœud, ou point `(lat, lon)` hors dépôt. Un point est cherché dans la
    matrice (`location_node_id`) ; absent, le tronçon est estimé comme le repli sans OSRM (§7.2) :
    haversine × `haversine_factor`, vitesse `default_avg_speed_kmh`."""
    if not isinstance(origin, tuple):
        return matrix.distance(origin, dest_id), matrix.duration(origin, dest_id)
    lat, lon = origin
    node_id = location_node_id(lat, lon)
    for depot in problem.depots:  # point confondu avec un dépôt : tronçon de la matrice
        if location_node_id(depot.lat, depot.lon) == node_id:
            node_id = depot.id
            break
    try:
        return matrix.distance(node_id, dest_id), matrix.duration(node_id, dest_id)
    except KeyError:
        pass
    params = problem.params
    dest_lat, dest_lon = _coords(problem, dest_id)
    meters = haversine_m(lat, lon, dest_lat, dest_lon) * params.haversine_factor
    speed_m_s = params.default_avg_speed_kmh * 1000.0 / 3600.0
    return int(round(meters)), int(round(meters / speed_m_s))


def departure_point(trip: TripD) -> str | Location:
    """Point d'où part le premier tronçon de livraison : le dépôt si la tournée y charge (ou n'a pas
    d'autre point de départ), sinon son point de départ hors dépôt (RP-02, RP-03, RJ-03)."""
    if trip.loads_at_depot or trip.start_location is None:
        return trip.depot_id
    return trip.start_location


def schedule_trip(
    trip: TripD,
    problem: PlanningProblem,
    matrix: Matrix,
    *,
    start_s: int | None = None,
    transfer: bool | None = None,
) -> TripD:
    """Recalcule en place les horaires et distances de `trip` et la renvoie. Fonction unique du moteur,
    de l'édition manuelle et des pannes (RP-02, RP-03).

    `start_s` : par défaut `trip.start_s`, jamais avant le début de journée. `transfer` : la tournée
    commence par un transbordement (RP-02) ; `None` garde `trip.transfer_at_start`, sinon la valeur
    donnée y est enregistrée. Chronologies :

    - chargement au dépôt, départ du dépôt (MVP) : `start_s` = arrivée au dépôt, reculée à son
      ouverture → attente + chargement → `depart_s` → arrêts → `return_s` ;
    - chargement au dépôt, départ d'un point hors dépôt (`start_location`, RJ-03) : `start_s` = départ
      du point → trajet d'approche jusqu'au dépôt (compté dans la distance), attente de l'ouverture
      éventuelle → attente + chargement → `depart_s` → arrêts → `return_s` ;
    - sans chargement (`loads_at_depot = False` : RP-02, reprise RP-03, produit à bord RJ-03) :
      `start_s` = présence au point de départ (`start_location`, ou le dépôt) ; `depart_s` = `start_s`
      (+ `transfer_time_min` si transbordement) ; ni attente ni horaires du dépôt.

    Le retour se fait toujours au dépôt de la tournée (`depot_id`). RM-11 compte `return_s − depart_s`.
    À chaque arrêt : `arrival_s` = début de service (après attente éventuelle de l'ouverture),
    `departure_s` = arrival_s + temps de dépotage de la station.
    """
    depot = problem.depot(trip.depot_id)
    params = problem.params
    tolerance_s = params.window_tolerance_min * 60
    if transfer is not None:
        trip.transfer_at_start = transfer

    begin = trip.start_s if start_s is None else start_s
    begin = max(begin, params.day_start_s)
    total_distance = 0
    if not trip.loads_at_depot:
        trip.start_s = begin
        trip.depart_s = begin + (params.transfer_time_min * 60 if trip.transfer_at_start else 0)
    elif trip.start_location is None:
        begin = earliest_service_start(begin, depot.windows, 0)
        trip.start_s = begin
        trip.depart_s = begin + problem.depot_wait_s(depot) + problem.loading_s()
    else:
        approach_m, approach_s = leg(problem, matrix, trip.start_location, depot.id)
        total_distance += approach_m
        at_depot = earliest_service_start(begin + approach_s, depot.windows, 0)
        trip.start_s = begin
        trip.depart_s = at_depot + problem.depot_wait_s(depot) + problem.loading_s()

    clock = trip.depart_s
    previous: str | Location = departure_point(trip)
    for index, stop in enumerate(trip.stops, start=1):
        station = problem.station(stop.station_id)
        leg_distance, leg_duration = leg(problem, matrix, previous, station.id)
        raw_arrival = clock + leg_duration
        stop.seq = index
        stop.distance_from_prev_m = leg_distance
        stop.arrival_s = earliest_service_start(raw_arrival, stop_windows(problem, stop), tolerance_s)
        stop.departure_s = stop.arrival_s + problem.unload_s(station)
        total_distance += leg_distance
        clock = stop.departure_s
        previous = station.id

    back_distance, back_duration = leg(problem, matrix, previous, depot.id)
    total_distance += back_distance
    trip.return_s = clock + back_duration
    trip.distance_m = total_distance
    trip.duration_s = trip.return_s - trip.depart_s
    return trip
