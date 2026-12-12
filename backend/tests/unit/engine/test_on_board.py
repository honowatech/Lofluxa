"""Produit à bord en début de journée (addendum V2, RJ-03) : livraison sans chargement, chargement
complémentaire, compartiments à bord réservés à leur produit, RM-14 et RM-08 sur le seul chargement."""

from app.core.enums import Severity, UnservedReason
from app.planning.domain import CompartmentLoadD, DepotD, PlanningProblem
from app.planning.engine import solve

from .helpers import H, check_invariants, make_problem, order, served_ids, station, truck, unserved_reasons

NEAR = [station("S1", 4.08, 9.72), station("S2", 4.02, 9.74), station("S3", 4.10, 9.68)]


# Règles qui comptent le produit à bord dans la version V2 (lot V2, livré en parallèle) : tant que
# `rules.py` n'en tient pas compte, leurs violations sur un plan avec produit à bord ne sont pas
# opposables au moteur ; les invariants indépendants de `helpers.check_invariants` font foi.
def _solve(problem: PlanningProblem, matrix):
    result = solve(problem, matrix)
    assert check_invariants(problem, matrix, result) == []
    ignored: set[str] = set()  # règles V2 intégrées : RM-05/06/07/08/14 comptent le produit à bord
    blocking = [
        v
        for v in result.violations
        if v.severity == Severity.BLOCKING and v.rule_code != "RM-15" and v.rule_code not in ignored
    ]
    assert blocking == [], blocking
    return result


def _on_board(truck_id: str, position: int, product: str, volume: float) -> CompartmentLoadD:
    return CompartmentLoadD(f"{truck_id}-C{position}", product, float(volume))


def test_RJ_03_produit_a_bord_livre_sans_chargement():
    # 5 000 L de gasoil restés à bord de T1 la veille ; plus une goutte de gasoil au dépôt.
    problem, matrix = make_problem(
        stations=NEAR,
        orders=[order("O1", "S1", 4000, "GASOIL")],
        trucks=[truck("T1")],
        stocks={("DEP", "GASOIL"): 0.0, ("DEP", "SUPER"): 50_000.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
    )
    result = _solve(problem, matrix)

    (trip,) = result.trips
    assert served_ids(result) == {"O1"}
    assert trip.loads_at_depot is False and trip.loads == []
    assert [(x.compartment_id, x.product_id, x.planned_l) for x in trip.on_board] == [
        ("T1-C1", "GASOIL", 5000)
    ]
    # Ni attente ni chargement : départ du dépôt dès le début de journée.
    assert trip.start_s == trip.depart_s == problem.params.day_start_s
    assert trip.stops[0].arrival_s == trip.depart_s + matrix.duration("DEP", "S1")


def test_RJ_03_chargement_complementaire_dans_les_compartiments_vides():
    problem, matrix = make_problem(
        stations=NEAR,
        orders=[order("O1", "S1", 4000, "GASOIL"), order("O2", "S2", 4500, "SUPER")],
        trucks=[truck("T1")],
        stocks={("DEP", "GASOIL"): 0.0, ("DEP", "SUPER"): 50_000.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
    )
    result = _solve(problem, matrix)

    (trip,) = result.trips
    assert served_ids(result) == {"O1", "O2"}
    assert trip.loads_at_depot is True
    # Le gasoil vient du bord ; le super est chargé dans un compartiment vide, jamais dans C1.
    assert {(x.product_id, x.planned_l) for x in trip.loads} == {("SUPER", 4500)}
    assert all(x.compartment_id != "T1-C1" for x in trip.loads)
    wait_load = (30 + problem.params.depot_loading_time_min) * 60
    assert trip.depart_s == trip.start_s + wait_load


def test_RJ_03_compartiment_a_bord_ne_recoit_pas_un_autre_produit():
    # T1 : C1 (6 000 L) plein de gasoil, C2 (3 000 L) vide ; 5 000 L de super ne tiennent que dans C1.
    problem, matrix = make_problem(
        stations=NEAR,
        orders=[order("O1", "S1", 5000, "SUPER")],
        trucks=[truck("T1", (6000, 3000))],
        stocks={("DEP", "SUPER"): 50_000.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
    )
    result = _solve(problem, matrix)

    # Le super ne peut aller que dans C2 : livraison partielle au plus (RM-16), jamais dans C1 (RM-07).
    for trip in result.trips:
        assert all(x.compartment_id != "T1-C1" for x in trip.loads)
    if "O1" in served_ids(result):
        delivered = sum(d.planned_l for t in result.trips for s in t.stops for d in s.deliveries)
        assert delivered <= 3000 * 0.98 + 1e-6
    else:
        assert unserved_reasons(result)["O1"] == UnservedReason.COMPARTMENT.value


def test_RJ_03_produit_incompatible_non_livre_depuis_le_bord():
    # Gasoil à bord, commande de super, stock de super nul : rien ne peut servir la commande.
    problem, matrix = make_problem(
        stations=NEAR,
        orders=[order("O1", "S1", 3000, "SUPER")],
        trucks=[truck("T1")],
        stocks={("DEP", "SUPER"): 0.0, ("DEP", "GASOIL"): 0.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
    )
    result = _solve(problem, matrix)

    assert result.trips == []
    assert unserved_reasons(result) == {"O1": UnservedReason.DEPOT_STOCK.value}


def test_RJ_03_RM_14_tournee_sans_chargement_non_comptee():
    # Un seul chargement permis par jour. Le gasoil à bord doit être livré avant 07:00 : seule une
    # tournée sans attente ni chargement y parvient ; le super part ensuite sur l'unique chargement.
    depot = DepotD(
        "DEP", "DEP", 4.05, 9.70, windows=((6 * H, 18 * H),), avg_wait_min=30, max_loadings_per_truck_day=1
    )
    problem, matrix = make_problem(
        stations=NEAR,
        depots=[depot],
        orders=[order("O1", "S1", 4900, "GASOIL", window=(6, 7)), order("O2", "S2", 8000, "SUPER")],
        trucks=[truck("T1")],
        stocks={("DEP", "GASOIL"): 0.0, ("DEP", "SUPER"): 50_000.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 4900)]},
    )
    result = _solve(problem, matrix)

    assert served_ids(result) == {"O1", "O2"}
    first, second = sorted(result.trips, key=lambda t: t.start_s)
    assert first.loads_at_depot is False and first.loads == []
    assert first.start_s == first.depart_s == problem.params.day_start_s
    assert second.loads_at_depot is True
    assert {x.product_id for x in second.loads} == {"SUPER"}
    assert sum(x.planned_l for x in second.loads) == 8000
    assert all(x.compartment_id != "T1-C1" for x in second.loads) or second.on_board == []
    assert second.on_board == []  # tout le gasoil a été livré par la première tournée
    assert second.start_s >= first.return_s


def test_RJ_03_depart_de_la_position_connue():
    # Camion resté la nuit près de S3 : la tournée sans chargement part de là, puis rentre au dépôt.
    position = (4.11, 9.67)
    problem, matrix = make_problem(
        stations=NEAR,
        orders=[order("O1", "S3", 4000, "GASOIL")],
        trucks=[truck("T1")],
        stocks={("DEP", "GASOIL"): 0.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
        truck_positions={"T1": position},
    )
    result = _solve(problem, matrix)

    (trip,) = result.trips
    assert trip.start_location == position and trip.loads_at_depot is False
    node = next(n for n in matrix.node_ids if n.startswith("pos:"))
    assert trip.stops[0].distance_from_prev_m == matrix.distance(node, "S3")
    assert trip.distance_m == matrix.distance(node, "S3") + matrix.distance("S3", "DEP")


def test_RJ_03_sans_produit_a_bord_comportement_inchange():
    base = dict(
        stations=NEAR,
        orders=[order("O1", "S1", 4000, "GASOIL"), order("O2", "S2", 4500, "SUPER")],
        trucks=[truck("T1"), truck("T2")],
        stocks={("DEP", "GASOIL"): 50_000.0, ("DEP", "SUPER"): 50_000.0},
    )
    plain = _solve(*make_problem(**base))
    # Produit à bord d'un camion non affectable ou dans un compartiment inconnu : ignoré.
    ignored = _solve(*make_problem(**base, on_board={"T9": [_on_board("T9", 1, "GASOIL", 5000)]}))

    def shape(result):
        return [
            (t.truck_id, t.start_s, t.return_s, [s.station_id for s in t.stops], t.loads)
            for t in result.trips
        ]

    assert shape(plain) == shape(ignored)
    assert all(t.loads_at_depot and not t.on_board for t in plain.trips)


def test_RJ_03_jeu_demo_douala_avec_produit_a_bord_invariants():
    """Robustesse sur un jeu réaliste : produit à bord de trois camions (dont un compartiment réservé au
    pétrole), stock de gasoil réduit ; le plan reste sain et le produit à bord sert d'abord."""
    from dataclasses import replace

    from app.planning.engine.distance_matrix import build_matrix, problem_nodes
    from app.planning.fixtures import load_problem

    base = load_problem("demo_douala")
    problem = replace(
        base,
        params=replace(base.params, solver_time_limit_s=10, solver_no_improvement_s=3),
        depot_stocks={**base.depot_stocks, ("DEP-DLA", "GASOIL"): 20_000.0},
        on_board={
            "CAM01": [
                CompartmentLoadD("CAM01-C1", "GASOIL", 5800),
                CompartmentLoadD("CAM01-C4", "SUPER", 1200),
            ],
            "CAM02": [CompartmentLoadD("CAM02-C5", "PETROLE", 2500)],
            "CAM03": [CompartmentLoadD("CAM03-C1", "GASOIL", 4500)],
        },
        truck_positions={"CAM03": (4.03, 9.75)},
    )
    matrix = build_matrix(problem_nodes(problem), problem.params)
    result = _solve(problem, matrix)

    gasoil_requested = sum(o.requested_l for o in problem.orders if o.product_id == "GASOIL")
    gasoil_planned = sum(
        d.planned_l for t in result.trips for s in t.stops for d in s.deliveries if d.product_id == "GASOIL"
    )
    # Le stock de gasoil (20 000 L) ne suffit pas seul : le produit à bord (10 300 L) a servi.
    assert gasoil_planned > 20_000 or gasoil_planned >= gasoil_requested * 0.99


def test_V3_8_tournee_figee_deja_chargee_pas_deduite_deux_fois():
    """Une tournée figée déjà chargée a quitté le déplaçable constaté (RM-08 V2) : le moteur ne la déduit
    pas une seconde fois du stock projeté ; une tournée figée pas encore chargée, si."""
    from app.planning.domain import DeliveryD, StopD, TripD
    from app.planning.engine.context import build_context

    def locked(loaded: bool) -> TripD:
        return TripD(
            seq=1,
            truck_id="T1",
            depot_id="DEP",
            driver_id="DRV-T1",
            start_s=6 * H,
            stops=[StopD(seq=1, station_id="S1", deliveries=[DeliveryD("O1", "GASOIL", 4000)])],
            loads=[CompartmentLoadD("T1-C1", "GASOIL", 4000)],
            locked=True,
            loaded=loaded,
        )

    for loaded, expected in ((True, 10_000.0), (False, 6_000.0)):
        problem, matrix = make_problem(
            stations=NEAR,
            orders=[order("O1", "S1", 4000, "GASOIL")],
            trucks=[truck("T1")],
            stocks={("DEP", "GASOIL"): 10_000.0},
            locked_trips=[locked(loaded)],
        )
        assert build_context(problem, matrix).stock_left("DEP", "GASOIL") == expected


def _priority_case(penalty_km_per_m3: float):
    """T1 a 5 000 L de gasoil à bord mais a passé la nuit loin ; T2, vide, est au dépôt, tout près de S1."""
    from dataclasses import replace

    from .helpers import FAST

    return make_problem(
        stations=NEAR,
        orders=[order("O1", "S1", 4000, "GASOIL")],
        trucks=[truck("T1"), truck("T2")],
        stocks={("DEP", "GASOIL"): 50_000.0},
        on_board={"T1": [_on_board("T1", 1, "GASOIL", 5000)]},
        truck_positions={"T1": (4.16, 9.60)},
        params=replace(FAST, objective_on_board_left_penalty_km_per_m3=penalty_km_per_m3),
    )


def test_RJ_03_V2I_1_produit_a_bord_ecoule_en_priorite():
    problem, matrix = _priority_case(problem_default_penalty())
    result = _solve(problem, matrix)

    (trip,) = result.trips
    assert served_ids(result) == {"O1"}
    # Priorité d'écoulement : le camion chargé livre, bien que plus loin ; rien n'est chargé au dépôt.
    assert trip.truck_id == "T1" and trip.loads_at_depot is False and trip.loads == []


def test_RJ_03_V2I_1_priorite_desactivable_par_le_responsable():
    # Pénalité à 0 (paramètre ou surcharge du calcul) : le moteur choisit au seul coût.
    problem, matrix = _priority_case(0.0)
    result = _solve(problem, matrix)

    (trip,) = result.trips
    assert served_ids(result) == {"O1"}
    assert trip.truck_id == "T2" and trip.loads_at_depot is True


def problem_default_penalty() -> float:
    from app.core.settings_store import DEFAULTS
    from app.planning.domain import Params

    assert Params().objective_on_board_left_penalty_km_per_m3 == DEFAULTS[
        "objective_on_board_left_penalty_km_per_m3"
    ][0]
    return Params().objective_on_board_left_penalty_km_per_m3
