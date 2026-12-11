"""Calcul des horaires d'une tournée (source unique moteur + édition manuelle)."""

from datetime import date

from app.core.enums import TruckSize
from app.core.geo import haversine_m
from app.planning.domain import (
    CompartmentD,
    DeliveryD,
    DepotD,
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
from app.planning.timing import lateness_s, leg, location_node_id, schedule_trip, stop_windows

H = 3600


def _problem() -> tuple[PlanningProblem, Matrix]:
    problem = PlanningProblem(
        day=date(2027, 1, 12),
        products=[ProductD("P1", "SUPER")],
        depots=[DepotD("D", "D", 4.05, 9.70, windows=((6 * H, 18 * H),), avg_wait_min=60)],
        stations=[
            StationD("S1", "S1", 4.06, 9.71, windows=((7 * H, 17 * H),), unload_time_min=30),
            StationD("S2", "S2", 4.07, 9.72, windows=((12 * H, 17 * H),), unload_time_min=30),
        ],
        trucks=[TruckD("T", "LT-1", TruckSize.MEDIUM, (CompartmentD("C1", 1, 10000),))],
        drivers=[],
        orders=[
            OrderD("O1", "S1", "P1", 5000),
            OrderD("O2", "S2", "P1", 4000, window=(13 * H, 14 * H)),
        ],
        params=Params(depot_loading_time_min=30, day_start_time="06:00"),
    )
    matrix = Matrix(
        node_ids=("D", "S1", "S2"),
        distance_m=[[0, 10_000, 20_000], [10_000, 0, 12_000], [20_000, 12_000, 0]],
        duration_s=[[0, 1200, 2400], [1200, 0, 1500], [2400, 1500, 0]],
    )
    return problem, matrix


def test_horaires_distances_et_attente_de_l_ouverture():
    problem, matrix = _problem()
    trip = TripD(
        seq=1,
        truck_id="T",
        depot_id="D",
        stops=[
            StopD(0, "S1", deliveries=[DeliveryD("O1", "P1", 5000)]),
            StopD(0, "S2", deliveries=[DeliveryD("O2", "P1", 4000)]),
        ],
    )
    schedule_trip(trip, problem, matrix)

    assert trip.start_s == 6 * H  # début de journée
    assert trip.depart_s == 6 * H + 60 * 60 + 30 * 60  # attente 60 min + chargement 30 min
    s1, s2 = trip.stops
    assert (s1.seq, s2.seq) == (1, 2)
    assert s1.arrival_s == trip.depart_s + 1200
    assert s1.departure_s == s1.arrival_s + 30 * 60
    # Arrivée brute à S2 vers 08:25 : on attend l'ouverture de la fenêtre de commande (13:00).
    assert stop_windows(problem, s2) == ((13 * H, 14 * H),)
    assert s2.arrival_s == 13 * H
    assert trip.return_s == s2.departure_s + 2400
    assert trip.distance_m == 10_000 + 12_000 + 20_000
    assert trip.duration_s == trip.return_s - trip.depart_s


def test_retard_mesure_par_rapport_a_la_fenetre():
    assert lateness_s(10 * H, ((7 * H, 17 * H),)) == 0
    assert lateness_s(17 * H + 600, ((7 * H, 17 * H),)) == 600
    assert lateness_s(6 * H, ((7 * H, 17 * H),)) == 0  # en avance : on attend, pas de retard


# --------------------------------------------------------------------------- addendum V2 : hors dépôt

# Lieu d'une panne entre le dépôt et S1, absent de la matrice : tronçons estimés par le repli haversine.
BREAKDOWN = (4.055, 9.705)


def _remaining_trip(**kwargs) -> TripD:
    return TripD(
        seq=1,
        truck_id="T",
        depot_id="D",
        stops=[StopD(0, "S1", deliveries=[DeliveryD("O1", "P1", 5000)])],
        **kwargs,
    )


def _haversine_leg(problem, origin, dest_lat, dest_lon) -> tuple[int, int]:
    params = problem.params
    meters = haversine_m(*origin, dest_lat, dest_lon) * params.haversine_factor
    return int(round(meters)), int(round(meters / (params.default_avg_speed_kmh / 3.6)))


def test_RP_02_horaires_transbordement():
    problem, matrix = _problem()
    trip = _remaining_trip(start_location=BREAKDOWN, loads_at_depot=False)
    schedule_trip(trip, problem, matrix, start_s=10 * H, transfer=True)

    # Présence au lieu de la panne à 10:00, transbordement (45 min), ni attente ni chargement au dépôt.
    assert trip.transfer_at_start is True
    assert trip.start_s == 10 * H
    assert trip.depart_s == 10 * H + problem.params.transfer_time_min * 60
    first_m, first_s = _haversine_leg(problem, BREAKDOWN, 4.06, 9.71)
    (stop,) = trip.stops
    assert stop.distance_from_prev_m == first_m
    assert stop.arrival_s == trip.depart_s + first_s
    # Retour au dépôt du camion ; RM-11 compte depuis le départ du lieu de la panne.
    assert trip.return_s == stop.departure_s + 1200
    assert trip.distance_m == first_m + 10_000
    assert trip.duration_s == trip.return_s - trip.depart_s

    # Recalcul (édition manuelle) : le transbordement est conservé sans le redemander.
    schedule_trip(trip, problem, matrix, start_s=11 * H)
    assert trip.depart_s == 11 * H + problem.params.transfer_time_min * 60


def test_RP_03_horaires_reprise_apres_depannage():
    problem, matrix = _problem()
    # Panne à 09:00, dépannage estimé à 2 h : la même tournée reprend à 11:00 du lieu de la panne.
    trip = _remaining_trip(start_location=BREAKDOWN, loads_at_depot=False)
    schedule_trip(trip, problem, matrix, start_s=9 * H + 2 * H)

    assert trip.start_s == trip.depart_s == 11 * H  # ni transbordement, ni attente, ni chargement
    first_m, first_s = _haversine_leg(problem, BREAKDOWN, 4.06, 9.71)
    assert trip.stops[0].arrival_s == 11 * H + first_s
    assert trip.distance_m == first_m + 10_000


def test_horaires_depart_hors_depot_matrice_prioritaire_sur_le_repli():
    problem, _ = _problem()
    node = location_node_id(*BREAKDOWN)
    matrix = Matrix(
        node_ids=("D", "S1", "S2", node),
        distance_m=[
            [0, 10_000, 20_000, 0],
            [10_000, 0, 12_000, 0],
            [20_000, 12_000, 0, 0],
            [3000, 7000, 0, 0],
        ],
        duration_s=[[0, 1200, 2400, 0], [1200, 0, 1500, 0], [2400, 1500, 0, 0], [300, 700, 0, 0]],
    )
    assert leg(problem, matrix, BREAKDOWN, "S1") == (7000, 700)
    # Un point confondu avec le dépôt est le dépôt.
    assert leg(problem, matrix, (4.05, 9.70), "S1") == (10_000, 1200)


def test_RJ_03_horaires_sans_chargement_depuis_le_depot():
    problem, matrix = _problem()
    trip = _remaining_trip(loads_at_depot=False)
    schedule_trip(trip, problem, matrix, start_s=5 * H)

    # Produit déjà à bord, camion au dépôt : départ dès le début de journée, sans attente ni chargement.
    assert trip.start_s == trip.depart_s == 6 * H
    assert trip.stops[0].arrival_s == 7 * H  # trajet de 20 min, puis attente de l'ouverture de S1
    assert trip.distance_m == 20_000


def test_RJ_03_horaires_chargement_complementaire_apres_approche():
    problem, matrix = _problem()
    trip = _remaining_trip(start_location=BREAKDOWN)
    schedule_trip(trip, problem, matrix, start_s=8 * H)

    approach_m, approach_s = _haversine_leg(problem, BREAKDOWN, 4.05, 9.70)
    # Départ de la position à 08:00, approche jusqu'au dépôt, attente 60 min + chargement 30 min.
    assert trip.start_s == 8 * H
    assert trip.depart_s == 8 * H + approach_s + 90 * 60
    assert trip.stops[0].arrival_s == trip.depart_s + 1200  # premier tronçon depuis le dépôt
    assert trip.distance_m == approach_m + 10_000 + 10_000
