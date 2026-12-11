"""Rejeu du registre (`app/stock/ledger.py`) : calcul pur des trois stocks, sans base de données."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.enums import StockMovementKind as K
from app.core.enums import StockMovementStatus as S
from app.stock.ledger import replay

D1, D2 = uuid.uuid4(), uuid.uuid4()  # dépôts
SUPER, GASOIL = uuid.uuid4(), uuid.uuid4()
T1, T2 = uuid.uuid4(), uuid.uuid4()  # camions
C11, C12, C21 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()  # compartiments
ST = uuid.uuid4()
_seq = iter(range(1, 10_000))


def h(hour: int, day: int = 12) -> datetime:
    return datetime(2027, 1, day, hour, tzinfo=UTC)


@dataclass
class M:
    kind: K
    volume_l: Decimal
    occurred_at: datetime
    product_id: uuid.UUID = SUPER
    status: S = S.DONE
    depot_id: uuid.UUID | None = None
    truck_id: uuid.UUID | None = None
    compartment_id: uuid.UUID | None = None
    to_truck_id: uuid.UUID | None = None
    to_compartment_id: uuid.UUID | None = None
    station_id: uuid.UUID | None = None
    trip_id: uuid.UUID | None = None
    refs: dict = field(default_factory=dict)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    seq: int = field(default_factory=lambda: next(_seq))


def count(v, at, depot=D1, product=SUPER):
    return M(K.COUNT, Decimal(v), at, product, depot_id=depot)


def load(v, at, comp=C11, truck=T1, depot=D1, product=SUPER, trip=None):
    return M(
        K.LOADING, Decimal(v), at, product, depot_id=depot, truck_id=truck, compartment_id=comp, trip_id=trip
    )


def deliver(v, at, comp=C11, truck=T1, product=SUPER):
    return M(K.DELIVERY, Decimal(v), at, product, truck_id=truck, compartment_id=comp, station_id=ST)


def test_RS_01_inventaire_fixe_le_deplacable_sans_compter_le_charge():
    ledger = replay([count(50_000, h(6)), load(10_000, h(7)), count(39_000, h(8))])
    state = ledger.depots[(D1, SUPER)]
    assert state.movable_l == Decimal(39_000)
    # Le chargé reste en transit, il ne fait pas partie de l'inventaire.
    assert ledger.in_transit_by_origin()[(D1, SUPER)] == Decimal(10_000)


def test_RS_02_ecart_inventaire_et_premier_inventaire_sans_ecart():
    first, second = count(50_000, h(6)), count(39_000, h(8))
    ledger = replay([first, load(10_000, h(7)), second])
    assert ledger.count_variances[first.id] is None
    assert ledger.count_variances[second.id] == Decimal(-1_000)  # 39 000 − (50 000 − 10 000)
    assert ledger.depots[(D1, SUPER)].last_count_variance_l == Decimal(-1_000)


def test_RS_03_reception_prevue_hors_deplacable_reception_realisee_dedans():
    planned = M(K.RECEIPT, Decimal(5_000), h(9), depot_id=D1, status=S.PLANNED)
    done = M(K.RECEIPT, Decimal(2_000), h(10), depot_id=D1)
    ledger = replay([count(1_000, h(6)), planned, done])
    assert ledger.depots[(D1, SUPER)].movable_l == Decimal(3_000)


def test_RS_04_chargement_en_litres_observes():
    ledger = replay([count(20_000, h(6)), load("10120.50", h(7))])
    assert ledger.depots[(D1, SUPER)].movable_l == Decimal("9879.50")


def test_RS_05_mouvement_annule_ne_compte_jamais():
    wrong = load(10_000, h(7))
    wrong.status = S.CANCELLED
    adjustment = M(K.ADJUSTMENT, Decimal(10_000), h(12), depot_id=D1)
    ledger = replay([count(20_000, h(6)), wrong, adjustment])
    assert ledger.depots[(D1, SUPER)].movable_l == Decimal(20_000)
    assert not ledger.lots


def test_RS_06_conservation_toutes_natures():
    movements = [
        count(50_000, h(6)),
        count(8_000, h(6), depot=D2),
        M(K.RECEIPT, Decimal(4_000), h(6, 13), depot_id=D1),
        load(10_000, h(7), comp=C11),
        load(5_000, h(7), comp=C12, depot=D2),
        deliver(6_000, h(9)),
        M(
            K.TRANSFER,
            Decimal(2_000),
            h(10),
            truck_id=T1,
            compartment_id=C11,
            to_truck_id=T2,
            to_compartment_id=C21,
        ),
        M(K.RETURN, Decimal(1_000), h(11), truck_id=T1, compartment_id=C11, depot_id=D2),
        M(K.LOSS, Decimal(500), h(11), truck_id=T1, compartment_id=C12),
        count(43_500, h(18)),  # écart −500
    ]
    ledger = replay(movements)
    assert ledger.conservation_gap(SUPER) == 0
    # À chaque étape aussi.
    for index in range(1, len(movements) + 1):
        assert replay(movements[:index]).conservation_gap(SUPER) == 0


def test_RS_06_prelevement_superieur_au_transit_rompt_la_conservation():
    over = deliver(12_000, h(9))
    ledger = replay([count(50_000, h(6)), load(10_000, h(7)), over])
    assert [s.movement_id for s in ledger.shortfalls] == [over.id]
    assert ledger.conservation_gap(SUPER) == Decimal(-2_000)


def test_RS_11_transbordement_garde_le_depot_d_origine():
    ledger = replay(
        [
            load(3_000, h(7), comp=C11, depot=D1),
            load(2_000, h(8), comp=C11, depot=D2),
            M(
                K.TRANSFER,
                Decimal(4_000),
                h(10),
                truck_id=T1,
                compartment_id=C11,
                to_truck_id=T2,
                to_compartment_id=C21,
            ),
        ]
    )
    moved = {lot.origin_depot_id: lot.volume_l for lot in ledger.compartment_content(T2, C21)}
    # Premier entré, premier sorti : tout D1 puis 1 000 L de D2.
    assert moved == {D1: Decimal(3_000), D2: Decimal(1_000)}
    assert {lot.origin_depot_id: lot.volume_l for lot in ledger.compartment_content(T1, C11)} == {
        D2: Decimal(1_000)
    }
    assert all(lot.since in (h(7), h(8)) for lot in ledger.compartment_content(T2, C21))


def test_RS_10_tournee_suivante_prend_en_charge_le_produit_a_bord():
    first, second = uuid.uuid4(), uuid.uuid4()
    ledger = replay([load(3_000, h(7), comp=C11, trip=first), load(2_000, h(7, 13), comp=C12, trip=second)])
    assert {lot.trip_id for lots in ledger.lots.values() for lot in lots} == {second}


def test_replay_jusqu_a_un_instant():
    ledger = replay([count(1_000, h(6)), count(2_000, h(9))], until=h(8))
    assert ledger.depots[(D1, SUPER)].movable_l == Decimal(1_000)
