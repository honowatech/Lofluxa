"""Tournées figées des autres plans publiés du jour (question L5-34) vues du moteur.

Le service de plans les passe dans `problem.locked_trips`, sans livraisons ni plan de chargement,
numérotées à partir de `FOREIGN_SEQ_BASE + 1`. Elles occupent camions et chauffeurs (RM-02), comptent
dans les chargements par camion et par dépôt (RM-14) et dans la durée de service cumulée (RM-11).
Le moteur doit les rendre telles quelles, sans jamais les compléter ni les renuméroter.
"""

import copy
from dataclasses import replace

import pytest

from app.core.enums import Severity
from app.planning.domain import DepotD, StopD, TripD
from app.planning.engine import or_tools_solver, solve
from app.planning.engine.distance_matrix import build_matrix, problem_nodes
from app.planning.engine.routing_model import RoutingOutcome
from app.planning.mapping import FOREIGN_SEQ_BASE

from .helpers import FAST, H, check_invariants, driver, make_problem, order, served_ids, station, truck

NEAR = [
    station("S1", 4.08, 9.72),
    station("S2", 4.02, 9.74),
    station("S3", 4.10, 9.68),
    station("S4", 4.00, 9.66),
]


def foreign_trip(
    index: int,
    truck_id: str,
    driver_id: str | None,
    start_h: float,
    return_h: float,
    *,
    stations: tuple[str, ...] = ("S1",),
    depot_id: str = "DEP",
) -> TripD:
    """Tournée d'un autre plan publié, telle que `mapping.foreign_trips` la construit."""
    start, ret = int(start_h * H), int(return_h * H)
    depart = start + H
    step = (ret - depart) // (len(stations) + 1) if stations else 0
    stops = [
        StopD(
            seq=pos,
            station_id=station_id,
            arrival_s=depart + pos * step,
            departure_s=depart + pos * step + 1800,
            distance_from_prev_m=8000,
            status="planned",
            ref=f"arret-{index}-{pos}",
        )
        for pos, station_id in enumerate(stations, start=1)
    ]
    return TripD(
        seq=FOREIGN_SEQ_BASE + index,
        truck_id=truck_id,
        depot_id=depot_id,
        driver_id=driver_id,
        start_s=start,
        depart_s=depart,
        return_s=ret,
        distance_m=16000 * max(1, len(stations)),
        duration_s=ret - start,
        stops=stops,
        locked=True,
        ref=f"tournee-autre-plan-{index}",
    )


def _solve(problem, matrix):
    snapshots = copy.deepcopy([t for t in problem.locked_trips if t.seq > FOREIGN_SEQ_BASE])
    result = solve(problem, matrix)
    assert check_invariants(problem, matrix, result) == []
    # Rendues telles quelles : mêmes objets, inchangés, numéros réservés conservés.
    foreign = [t for t in result.trips if t.seq > FOREIGN_SEQ_BASE]
    assert len(foreign) == len(snapshots)
    for kept, snapshot in zip(sorted(foreign, key=lambda t: t.seq), snapshots, strict=True):
        assert kept == snapshot
        assert all(not s.deliveries for s in kept.stops) and kept.loads == []
    own_locked = {t.ref for t in problem.locked_trips if t.seq <= FOREIGN_SEQ_BASE}
    for trip in result.trips:
        if trip.seq <= FOREIGN_SEQ_BASE and trip.ref not in own_locked:
            assert trip.ref is None and not trip.locked
    assert len({t.seq for t in result.trips}) == len(result.trips)
    return result


def _own(result):
    return [t for t in result.trips if t.seq <= FOREIGN_SEQ_BASE]


def _no_overlap(trip, other):
    return trip.return_s <= other.start_s or other.return_s <= trip.start_s


def test_RM_02_tournee_figee_d_un_autre_plan_rendue_telle_quelle_et_camion_occupe():
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 5)]
    trucks = [truck("T1"), truck("T2")]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=trucks)
    busy = foreign_trip(1, "T1", "DRV-T1", 6, 11, stations=("S1", "S2"))
    problem.locked_trips = [busy]
    result = _solve(problem, matrix)

    assert served_ids(result) == {o.id for o in orders}
    for trip in _own(result):
        assert trip.seq < FOREIGN_SEQ_BASE
        if trip.truck_id == "T1" or trip.driver_id == "DRV-T1":
            assert _no_overlap(trip, busy)
    blocking = [v for v in result.violations if v.severity == Severity.BLOCKING]
    assert blocking == [], blocking


def test_tournee_figee_sans_arret_ne_fait_pas_echouer_le_moteur():
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 3)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1"), truck("T2")])
    empty = foreign_trip(1, "T1", "DRV-T1", 6, 10, stations=())
    problem.locked_trips = [empty]
    result = _solve(problem, matrix)
    assert served_ids(result) == {"O1", "O2"}
    for trip in _own(result):
        if trip.truck_id == "T1" or trip.driver_id == "DRV-T1":
            assert _no_overlap(trip, empty)


def test_RM_14_chargements_des_autres_plans_comptes_par_camion_et_par_depot():
    depot = DepotD("DEP", "DEP", 4.05, 9.70, windows=((6 * H, 18 * H),), avg_wait_min=30)
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 5)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1")], depots=[depot])
    # Deux chargements par jour (défaut) : le camion les a déjà faits dans un autre plan publié.
    problem.locked_trips = [
        foreign_trip(1, "T1", "DRV-T1", 6, 8.5),
        foreign_trip(2, "T1", "DRV-T1", 8.5, 11),
    ]
    result = _solve(problem, matrix)
    assert _own(result) == []
    assert {u.reason_code.value for u in result.unserved} == {"no_truck"}

    # Un seul chargement déjà fait : il en reste un, une seule nouvelle tournée.
    problem.locked_trips = [foreign_trip(1, "T1", "DRV-T1", 6, 8.5)]
    result = _solve(problem, matrix)
    assert len(_own(result)) == 1


def test_RM_14_chargement_d_un_autre_plan_lie_le_camion_a_son_depot():
    other = DepotD("DEP2", "DEP2", 4.06, 9.71, windows=((6 * H, 18 * H),), avg_wait_min=30)
    orders = [order("O1", "S1", 6000)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1")])
    problem.depots = [*problem.depots, other]
    problem.locked_trips = [foreign_trip(1, "T1", "DRV-T1", 6, 8.5, depot_id="DEP2")]
    matrix = build_matrix(problem_nodes(problem), problem.params)
    result = _solve(problem, matrix)
    assert {t.depot_id for t in _own(result)} == {"DEP2"}


def test_RM_11_duree_de_service_des_autres_plans_comptee():
    # 9 h 30 de service déjà faites par le camion et son chauffeur : il reste 1 h 30, trop peu pour
    # une tournée de deux arrêts, assez pour un aller-retour court.
    orders = [order("O1", "S1", 6000), order("O3", "S3", 6000)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1")])
    busy = foreign_trip(1, "T1", "DRV-T1", 6, 16.5)  # départ 7 h → retour 16 h 30 : 9 h 30
    problem.locked_trips = [busy]
    result = _solve(problem, matrix)
    worked = sum(t.return_s - t.depart_s for t in result.trips if t.driver_id == "DRV-T1")
    assert worked <= problem.params.max_service_s


def test_RM_11_chauffeur_engage_sur_un_autre_camion_dans_un_autre_plan():
    # Durée max de service : 6 h. Le chauffeur du jour de T1 a déjà fait 5 h de service sur T9 (camion
    # immobilisé depuis) dans le plan publié : il lui reste 1 h, soit un seul aller-retour court.
    orders = [order("O1", "S1", 6000), order("O3", "S3", 6000)]
    trucks = [truck("T1"), truck("T9", available_today=False)]
    drivers = [driver("D1", default_truck="T1")]
    problem, matrix = make_problem(
        stations=NEAR,
        orders=orders,
        trucks=trucks,
        drivers=drivers,
        params=replace(FAST, max_service_hours=6),
    )
    busy = foreign_trip(1, "T9", "D1", 6, 12)  # départ 7 h → retour 12 h : 5 h de service
    problem.locked_trips = [busy]
    result = _solve(problem, matrix)
    own = _own(result)
    assert len(own) == 1 and own[0].driver_id == "D1" and _no_overlap(own[0], busy)
    assert len(result.unserved) == 1


def test_RM_02_chauffeur_occupe_sur_un_autre_camion_dans_un_autre_plan():
    # D1 conduit T9 de 6 h à 10 h dans le plan publié ; il est le chauffeur du jour de T1.
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 4)]
    trucks = [truck("T1"), truck("T9", available_today=False)]
    drivers = [driver("D1", default_truck="T1")]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=trucks, drivers=drivers)
    busy = foreign_trip(1, "T9", "D1", 6, 10)
    problem.locked_trips = [busy]
    result = _solve(problem, matrix)
    assert _own(result), "le chauffeur reste disponible après 10 h"
    for trip in _own(result):
        assert _no_overlap(trip, busy)


def test_RM_02_repechage_contourne_la_tournee_d_un_autre_plan(monkeypatch):
    # Solveur neutralisé : tout passe par le repêchage (insertion, horaires, chauffeurs).
    monkeypatch.setattr(
        or_tools_solver,
        "solve_routing",
        lambda ctx, candidates, **kw: RoutingOutcome(routes=[], dropped=[c.order.id for c in candidates]),
    )
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 4)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1")])
    busy = foreign_trip(1, "T1", "DRV-T1", 6, 10, stations=("S4",))
    problem.locked_trips = [busy]
    result = _solve(problem, matrix)
    assert len(_own(result)) == 1  # un seul chargement restant (RM-14)
    assert served_ids(result)
    assert all(_no_overlap(t, busy) for t in _own(result))


@pytest.mark.parametrize("with_stops", [True, False])
def test_plusieurs_plans_et_tournee_verrouillee_du_plan_courant(with_stops):
    # Tournée verrouillée du plan courant (numéro 1) + tournées d'autres plans : numéros tous distincts.
    orders = [order(f"O{i}", f"S{i}", 6000) for i in range(1, 5)]
    problem, matrix = make_problem(stations=NEAR, orders=orders, trucks=[truck("T1"), truck("T2")])
    base = solve(problem, matrix)
    own_locked = copy.deepcopy(min(base.trips, key=lambda t: t.start_s))
    own_locked.locked, own_locked.ref, own_locked.seq = True, "verrouillee", 1
    stops = ("S2",) if with_stops else ()
    other = "T2" if own_locked.truck_id == "T1" else "T1"
    problem.locked_trips = [own_locked, foreign_trip(1, other, f"DRV-{other}", 6, 9, stations=stops)]
    problem.orders = [o for o in orders if o.id not in served_ids_of(own_locked)] + [
        o for o in orders if o.id in served_ids_of(own_locked)
    ]
    result = _solve(problem, matrix)
    assert served_ids(result) == {o.id for o in orders}
    assert sorted(t.seq for t in result.trips if t.locked) == [1, FOREIGN_SEQ_BASE + 1]


def served_ids_of(trip):
    return {d.order_id for s in trip.stops for d in s.deliveries}
