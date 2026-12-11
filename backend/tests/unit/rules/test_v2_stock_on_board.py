"""Addendum V2 (docs/SPEC_V2_Stock_Temps.md) : RM-08 sur le déplaçable projeté, produit à bord
(RM-05 / RM-06 / RM-07) et tournée sans chargement au dépôt (RM-10, RM-11, RM-14)."""

from app.core.enums import Severity
from app.planning.domain import CompartmentLoadD
from app.planning.violations import rules

from .builders import GASOIL, MIN, SUPER, H, compartment, driver, make_problem, simple_trip, stop, trip, truck


def _two_trucks(**overrides):
    return make_problem(
        trucks=[truck("T1"), truck("T2", "LT-002-BB")],
        drivers=[driver("DR1"), driver("DR2", "Paul")],
        **overrides,
    )


def _aboard(*loads: tuple[str, str, float]) -> list[CompartmentLoadD]:
    return [CompartmentLoadD(*load) for load in loads]


# ------------------------------------------------------------------ RM-08 V2


def test_RM_08_plan_partiellement_charge_seules_les_tournees_non_chargees_comptent():
    """Déplaçable projeté 6 000 L : la tournée 1, déjà chargée (5 000 L partis du dépôt), ne compte
    plus ; la tournée 2 (4 000 L) tient dans le déplaçable."""
    problem = _two_trucks(depot_stocks={("D1", SUPER): 6_000.0})
    loaded = trip(1, stops=[stop("S1", [("O1", SUPER, 5_000)])])
    loaded.loaded = True
    waiting = trip(2, truck_id="T2", driver_id="DR2", stops=[stop("S2", [("O9", SUPER, 4_000)])])
    assert rules.rm_08_depot_stock(problem, [loaded, waiting]) == []

    # Sans le chargement, les deux tournées demandent 9 000 L : bloquant.
    loaded.loaded = False
    violations = rules.rm_08_depot_stock(problem, [loaded, waiting])
    assert [(v.rule_code, v.severity) for v in violations] == [("RM-08", Severity.BLOCKING)]


def test_RM_08_statuts_d_une_tournee_chargee():
    assert {str(s) for s in rules.LOADED_TRIP_STATUSES} == {"loaded", "in_progress", "completed"}


def test_RM_08_message_deplacable_projete_depot_produit_et_heure():
    problem = _two_trucks(depot_stocks={("D1", SUPER): 6_000.0})
    trips = [
        trip(1, start_s=6 * H, stops=[stop("S1", [("O1", SUPER, 5_000)])]),
        trip(
            2,
            truck_id="T2",
            driver_id="DR2",
            start_s=7 * H + 30 * MIN,
            stops=[stop("S2", [("O9", SUPER, 4_000)])],
        ),
    ]
    (violation,) = rules.rm_08_depot_stock(problem, trips)
    assert violation.trip_seq is None
    message = violation.message
    assert "Dépôt DLA" in message and "9 000 L de SUPER" in message
    assert "pas encore chargés" in message and "déplaçable projeté de 6 000 L" in message
    assert "dépassement de 3 000 L" in message
    assert "Première tournée non couverte : 2, arrivée au dépôt à 07:30" in message


def test_RM_08_deux_plans_publies_pas_de_double_compte():
    """Le déplaçable projeté transmis (RS-09) est déjà net des chargements prévus de l'autre plan publié.
    Sa tournée, transmise pour les cumuls (`seq` > 9000, sans livraisons ni chargement, lot V3), ne
    compte pas une seconde fois."""
    # 10 000 L de déplaçable, dont 6 000 L réservés par l'autre plan → 4 000 L transmis.
    problem = _two_trucks(depot_stocks={("D1", SUPER): 4_000.0})
    own = trip(1, stops=[stop("S1", [("O1", SUPER, 4_000)])])
    foreign = trip(9001, truck_id="T2", driver_id="DR2", start_s=12 * H, locked=True)
    assert rules.rm_08_depot_stock(problem, [own, foreign]) == []
    assert rules.depot_pending_volumes(foreign) == {}


def test_RM_08_tournee_sans_chargement_au_depot_ne_prend_rien_au_deplacable():
    """Transbordement sur place (RP-02) : la tournée livre le produit reçu, sans passer au dépôt."""
    problem = make_problem(depot_stocks={("D1", SUPER): 0.0})
    relay = trip(1, stops=[stop("S1", [("O1", SUPER, 5_000)])])
    relay.loads_at_depot = False
    relay.on_board = _aboard(("C1", SUPER, 5_000))
    assert rules.depot_pending_volumes(relay) == {}
    assert rules.rm_08_depot_stock(problem, [relay]) == []


def test_RM_08_produit_a_bord_seul_le_complement_est_charge_au_depot():
    """RJ-03 : 3 000 L de SUPER déjà à bord, 5 000 L à livrer → 2 000 L à prendre au dépôt."""
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 5_000)])], loads=[("C1", SUPER, 2_000)])
    t.on_board = _aboard(("C1", SUPER, 3_000))
    assert rules.depot_pending_volumes(t) == {SUPER: 2_000}
    assert rules.rm_08_depot_stock(make_problem(depot_stocks={("D1", SUPER): 2_000.0}), [t]) == []
    blocked = rules.rm_08_depot_stock(make_problem(depot_stocks={("D1", SUPER): 1_500.0}), [t])
    assert [v.severity for v in blocked] == [Severity.BLOCKING]


def test_RM_08_stock_non_renseigne_reste_un_avertissement():
    problem = make_problem(depot_stocks={})
    (violation,) = [v for v in rules.rm_08_depot_stock(problem, [simple_trip()]) if "SUPER" in v.message]
    assert violation.severity == Severity.WARNING and "stock non renseigné" in violation.message


def test_RM_08_couverture_reception_prevue_avant_ou_apres_le_chargement():
    """Fonction partagée par RM-08 et l'alerte de pénurie (RS-08) : chaque chargement, dans l'ordre
    chronologique, dispose du déplaçable projeté à son heure (RS-07) moins ce qu'ont pris les
    précédents."""
    # Déplaçable 5 000 L ; réception de 6 000 L prévue entre le premier et le second chargement.
    assert rules.depot_stock_coverage([(4_000, 5_000), (6_000, 11_000)]) == [4_000, 6_000]
    # Réception prévue après le second chargement : elle ne compte pas encore pour lui.
    assert rules.depot_stock_coverage([(4_000, 5_000), (6_000, 5_000)]) == [4_000, 1_000]
    # Un chargement non couvert ne prend que ce qui reste ; le suivant profite d'une réception.
    assert rules.depot_stock_coverage([(8_000, 5_000), (3_000, 8_000)]) == [5_000, 3_000]
    assert rules.depot_stock_coverage([]) == []


# ------------------------------------------------------------------ RM-05 / RM-06 / RM-07 avec produit à bord


def test_RM_07_produit_a_bord_compatible_chargement_complementaire_du_meme_produit():
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 7_000)])], loads=[("C1", SUPER, 4_000)])
    t.on_board = _aboard(("C1", SUPER, 3_000))
    problem = make_problem()
    assert rules.rm_05_compartment_capacity(problem, [t]) == []
    assert rules.rm_06_compartment_single_product(problem, [t]) == []
    assert rules.rm_07_compartment_allowed_product(problem, [t]) == []


def test_RM_07_produit_a_bord_incompatible_chargement_d_un_autre_produit_bloquant():
    t = trip(
        1,
        stops=[stop("S1", [("O1", SUPER, 3_000)]), stop("S2", [("O2", GASOIL, 4_000)], seq=2)],
        loads=[("C1", GASOIL, 4_000)],
    )
    t.on_board = _aboard(("C1", SUPER, 3_000))
    problem = make_problem()
    violations = rules.rm_07_compartment_allowed_product(problem, [t])
    assert [(v.rule_code, v.severity, v.trip_seq) for v in violations] == [("RM-07", Severity.BLOCKING, 1)]
    assert "porte déjà SUPER à bord" in violations[0].message
    assert "chargement complémentaire de SUPER, pas de GASOIL" in violations[0].message
    # Signalé une seule fois : RM-06 ne le répète pas.
    assert rules.rm_06_compartment_single_product(problem, [t]) == []


def test_RM_07_produit_a_bord_non_autorise_dans_le_compartiment_bloquant():
    """Produit transbordé dans un compartiment qui ne l'accepte pas (RP-02)."""
    problem = make_problem(trucks=[truck(compartments=(compartment("C1", 1, 10_000, allowed={GASOIL}),))])
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 3_000)])])
    t.on_board = _aboard(("C1", SUPER, 3_000))
    violations = rules.rm_07_compartment_allowed_product(problem, [t])
    assert len(violations) == 1 and "n'est pas autorisé à recevoir SUPER" in violations[0].message


def test_RM_05_produit_a_bord_plus_complement_au_dela_de_la_capacite_bloquant():
    # C2 : 8 000 L, capacité utile 7 840 L (marge 2 %).
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 8_000)])], loads=[("C2", SUPER, 3_000)])
    t.on_board = _aboard(("C2", SUPER, 5_000))
    violations = rules.rm_05_compartment_capacity(make_problem(), [t])
    assert [(v.rule_code, v.severity) for v in violations] == [("RM-05", Severity.BLOCKING)]
    assert "8 000 L (dont 5 000 L déjà à bord)" in violations[0].message


def test_RM_05_le_produit_a_bord_couvre_les_livraisons():
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 5_000)])])
    t.on_board = _aboard(("C1", SUPER, 5_000))
    assert rules.rm_05_compartment_capacity(make_problem(), [t]) == []


def test_RM_06_produit_a_bord_deja_melange_bloquant():
    t = trip(1, stops=[stop("S1", [("O1", SUPER, 2_000), ("O2", GASOIL, 1_000)])])
    t.on_board = _aboard(("C1", SUPER, 2_000), ("C1", GASOIL, 1_000))
    violations = rules.rm_06_compartment_single_product(make_problem(), [t])
    assert [v.rule_code for v in violations] == ["RM-06"]


# ------------------------------------------------------------------ tournée sans chargement au dépôt


def _relay(seq: int = 1, **kw) -> object:
    t = trip(seq, start_s=19 * H, depart_s=19 * H + 45 * MIN, return_s=21 * H, **kw)
    t.loads_at_depot = False
    t.start_location = (4.10, 9.75)
    t.on_board = _aboard(("C1", SUPER, 5_000))
    return t


def test_RM_14_tournee_sans_chargement_au_depot_ne_compte_pas_de_chargement():
    problem = make_problem()
    loads = [trip(1, start_s=6 * H, return_s=9 * H), trip(2, start_s=9 * H, return_s=12 * H)]
    relay = _relay(3, stops=[stop("S1", [("O1", SUPER, 5_000)], arrival_s=20 * H)])
    assert rules.rm_14_max_loadings(problem, [*loads, relay]) == []
    relay.loads_at_depot = True
    assert [v.rule_code for v in rules.rm_14_max_loadings(problem, [*loads, relay])] == ["RM-14"]


def test_RM_10_tournee_sans_chargement_au_depot_hors_horaires_du_depot():
    """Le dépôt ferme à 18:00 ; la tournée part à 19:00 du lieu de la panne, sans passer au dépôt."""
    relay = _relay(stops=[stop("S1", [("O1", SUPER, 5_000)], arrival_s=16 * H)])
    assert rules.rm_10_time_windows(make_problem(), [relay]) == []


def test_RM_11_tournee_sans_chargement_au_depot_duree_depart_retour():
    relay = _relay()
    relay.depart_s, relay.return_s = 8 * H, 20 * H  # 12 h > 11 h
    violations = rules.rm_11_service_duration(make_problem(), [relay])
    assert [v.rule_code for v in violations] == ["RM-11"] and "12 h 00" in violations[0].message
