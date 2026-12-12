"""Registre de stock (addendum V2, lot V1) : règles RS-01 à RS-11 sur le service, avec la base."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.enums import OnBoardOutcome, PlanStatus, StockMovementKind, StockMovementStatus, TripStatus
from app.core.errors import ConflictError, RuleViolationError, ValidationAppError
from app.core.geo import point
from app.referentials.models import Depot
from app.stock import service
from app.stock.models import StockMovement
from app.stock.service import MovementIn
from tests.integration.loading.factory import at, make_trip_scenario
from tests.integration.stock.conftest import count, load


async def _second_depot(db) -> Depot:
    depot = Depot(code="SCDP-LIM", name="SCDP Limbé", location=point(4.02, 9.20))
    db.add(depot)
    await db.flush()
    return depot


def _remove(scenario, kind, index, code, liters, hour, **extra) -> MovementIn:
    return MovementIn(
        kind=kind,
        product_id=scenario.products[code].id,
        volume_l=Decimal(str(liters)),
        occurred_at=at(hour),
        truck_id=scenario.truck.id,
        compartment_id=scenario.compartments[index].id,
        **extra,
    )


# ── RS-01 à RS-04 : déplaçable, écarts, réceptions, unité ───────────────────


async def test_RS_01_inventaire_du_deplacable_sans_le_produit_charge(db, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=4)
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    _, variance = await count(db, scenario, "SUPER", 40_000, hour=8)

    assert variance == Decimal(0)  # le chargé ne fait plus partie du déplaçable
    view = await service.depot_stock(db, scenario.depot.id, scenario.products["SUPER"].id, at(9))
    assert (view.movable_l, view.in_transit_l, view.real_l) == (
        Decimal(40_000),
        Decimal(10_000),
        Decimal(50_000),
    )
    assert view.last_count_at == at(8)


async def test_RS_01_plusieurs_inventaires_par_jour_et_aucun_avant(db, scenario):
    product = scenario.products["SUPER"].id
    assert (await service.depot_stock(db, scenario.depot.id, product, at(9))).movable_l is None
    await count(db, scenario, "SUPER", 1_000, hour=6)
    await count(db, scenario, "SUPER", 1_500, hour=12)
    assert (await service.depot_stock(db, scenario.depot.id, product, at(9))).movable_l == Decimal(1_000)
    assert (await service.depot_stock(db, scenario.depot.id, product, at(13))).movable_l == Decimal(1_500)


async def test_RS_02_ecart_inventaire_enregistre_premier_inventaire_sans_ecart(db, scenario):
    first_id, first = await count(db, scenario, "SUPER", 50_000, hour=4)
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    second_id, second = await count(db, scenario, "SUPER", 39_000, hour=8)

    assert first is None
    assert second == Decimal(-1_000)  # 39 000 − (50 000 − 10 000)
    assert (await db.get(StockMovement, second_id)).variance_l == Decimal(-1_000)
    assert (await db.get(StockMovement, first_id)).variance_l is None
    view = await service.depot_stock(db, scenario.depot.id, scenario.products["SUPER"].id, at(9))
    assert view.last_count_variance_l == Decimal(-1_000)


async def test_RS_03_reception_prevue_puis_confirmee(db, scenario):
    product = scenario.products["SUPER"].id
    plan = {scenario.plan.id}  # la tournée du scénario est isolée (voir RS-07)
    await count(db, scenario, "SUPER", 10_000, hour=4)
    receipt = await service.plan_receipt(db, scenario.depot.id, product, Decimal(5_000), at(10))

    # Prévue : hors du déplaçable constaté, dans les projections à partir de son heure.
    before = await service.depot_stock(db, scenario.depot.id, product, at(9))
    assert before.movable_l == Decimal(10_000) and before.planned_receipts_l == Decimal(5_000)
    assert await service.projected_movable(
        db, scenario.depot.id, product, at(9), exclude_plan_ids=plan
    ) == Decimal(10_000)
    assert await service.projected_movable(
        db, scenario.depot.id, product, at(11), exclude_plan_ids=plan
    ) == Decimal(15_000)
    assert (await service.depot_stock(db, scenario.depot.id, product, at(11))).movable_l == Decimal(10_000)

    confirmed = await service.confirm_receipt(db, receipt.id, Decimal(4_800), at(10, 30))
    assert confirmed.status == StockMovementStatus.DONE
    assert confirmed.refs["expected_volume_l"] == "5000.00"
    after = await service.depot_stock(db, scenario.depot.id, product, at(11))
    assert after.movable_l == Decimal(14_800) and after.planned_receipts_l == 0
    assert await service.projected_movable(
        db, scenario.depot.id, product, at(11), exclude_plan_ids=plan
    ) == Decimal(14_800)
    with pytest.raises(ConflictError):
        await service.confirm_receipt(db, receipt.id, Decimal(4_800), at(10, 30))


async def test_RS_04_chargement_en_litres_observes(client, db, auth_headers, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=4)
    payload = scenario.loading_payload()
    payload["lines"][0]["observed_temp_c"] = 32  # le volume à 15 °C diffère du volume observé
    response = await client.post(
        f"/trips/{scenario.trip.id}/loading", json=payload, headers=await auth_headers("fleet")
    )
    assert response.status_code == 200, response.text

    rows = (
        (await db.execute(select(StockMovement).where(StockMovement.kind == StockMovementKind.LOADING)))
        .scalars()
        .all()
    )
    assert sorted(float(r.volume_l) for r in rows) == [5_000, 10_000, 10_000]
    first = next(r for r in rows if r.compartment_id == scenario.compartments[0].id)
    assert Decimal(first.refs["volume_15_l"]) < Decimal(10_000)  # information conservée
    assert first.occurred_at == at(7, 15)  # fin du chargement
    assert first.origin_depot_id == scenario.depot.id
    view = await service.depot_stock(db, scenario.depot.id, scenario.products["SUPER"].id, at(8))
    assert view.movable_l == Decimal(30_000) and view.in_transit_l == Decimal(20_000)


# ── RS-05 : annulation, ressaisie ────────────────────────────────────────────


async def test_RS_05_annulation_par_mouvement_d_ajustement(db, scenario):
    product = scenario.products["SUPER"].id
    await count(db, scenario, "SUPER", 10_000, hour=4)
    receipt = await service.plan_receipt(db, scenario.depot.id, product, Decimal(5_000), at(5))
    await service.confirm_receipt(db, receipt.id, Decimal(5_000), at(5))
    assert (await service.depot_stock(db, scenario.depot.id, product, at(6))).movable_l == Decimal(15_000)

    adjustment = await service.cancel_movement(db, receipt.id, "Réception saisie deux fois")

    assert adjustment.kind == StockMovementKind.ADJUSTMENT and adjustment.cancels_id == receipt.id
    assert adjustment.reason == "Réception saisie deux fois"
    assert receipt.status == StockMovementStatus.CANCELLED
    assert (await service.depot_stock(db, scenario.depot.id, product, at(6))).movable_l == Decimal(10_000)
    with pytest.raises(ConflictError):
        await service.cancel_movement(db, receipt.id, "encore")
    with pytest.raises(ConflictError):
        await service.cancel_movement(db, adjustment.id, "annuler l'annulation")
    with pytest.raises(ValidationAppError):
        await service.cancel_movement(db, receipt.id, "  ")


async def test_RS_05_annulation_refusee_si_le_produit_est_deja_livre(db, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=4)
    loading_id = await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    await service.record_movement(
        db,
        _remove(
            scenario, StockMovementKind.DELIVERY, 0, "SUPER", 8_000, 9, station_id=scenario.stations[0].id
        ),
    )
    with pytest.raises(RuleViolationError) as error:
        await service.cancel_movement(db, loading_id, "erreur")
    assert error.value.details[0]["rule_code"] == "RS-06"


async def test_RS_05_ressaisie_du_bon_annule_et_remplace(client, db, auth_headers, scenario):
    headers = await auth_headers("fleet")
    await count(db, scenario, "SUPER", 50_000, hour=4)
    for liters in (10_000, 9_500):
        payload = scenario.loading_payload()
        payload["lines"][0]["observed_l"] = liters
        response = await client.post(f"/trips/{scenario.trip.id}/loading", json=payload, headers=headers)
        assert response.status_code == 200, response.text

    rows = (await db.execute(select(StockMovement))).scalars().all()
    active = [r for r in rows if r.kind == StockMovementKind.LOADING and r.status == StockMovementStatus.DONE]
    cancelled = [r for r in rows if r.status == StockMovementStatus.CANCELLED]
    adjustments = [r for r in rows if r.kind == StockMovementKind.ADJUSTMENT]
    assert sorted(float(r.volume_l) for r in active) == [5_000, 9_500, 10_000]
    assert len(cancelled) == 3 and {a.cancels_id for a in adjustments} == {c.id for c in cancelled}
    view = await service.depot_stock(db, scenario.depot.id, scenario.products["SUPER"].id, at(8))
    assert view.movable_l == Decimal(30_500)


# ── RS-06 : conservation sur deux jours, toutes natures ─────────────────────


async def test_RS_06_conservation_toutes_natures_sur_deux_jours(client, db, auth_headers, products, scenario):
    headers = await auth_headers("fleet")
    other = await make_trip_scenario(db, products, suffix="-B", depot=scenario.depot)
    limbe = await _second_depot(db)
    super_id, gasoil_id = products["SUPER"].id, products["GASOIL"].id
    checkpoints = []

    async def check(label):
        for product in (super_id, gasoil_id):
            for moment in (at(23, 59), at(23, 59, day=scenario.plan.day.replace(day=13))):
                gap = await service.conservation_gap(db, product, moment)
                checkpoints.append((label, gap))
                assert gap == 0, label

    # Jour J : inventaires, réception prévue puis réalisée, chargement par le bon, livraisons par la saisie.
    await count(db, scenario, "SUPER", 60_000, hour=3)
    await count(db, scenario, "GASOIL", 20_000, hour=3)
    await service.record_count(db, limbe.id, super_id, Decimal(8_000), at(3))
    receipt = await service.plan_receipt(db, scenario.depot.id, super_id, Decimal(6_000), at(4))
    await service.confirm_receipt(db, receipt.id, Decimal(5_900), at(4, 30))
    await check("inventaires et réception")
    response = await client.post(
        f"/trips/{scenario.trip.id}/loading", json=scenario.loading_payload(), headers=headers
    )
    assert response.status_code == 200, response.text
    for status in ("at_depot", "loaded", "in_progress"):
        response = await client.put(
            f"/trips/{scenario.trip.id}/status", json={"status": status}, headers=headers
        )
        assert response.status_code == 200, response.text
    await check("chargement")
    stop = scenario.stops[0]
    body = {
        "actual_arrival_at": "2027-01-12T09:00:00Z",
        "deliveries": [{"order_id": str(d.order_id), "actual_l": 4_000} for d in stop.deliveries],
    }
    response = await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text
    await check("livraison")
    # Second camion chargé au dépôt, puis transbordement de Super vers lui.
    await service.record_movement(
        db,
        MovementIn(
            kind=StockMovementKind.LOADING,
            product_id=super_id,
            volume_l=Decimal(2_000),
            occurred_at=at(8),
            depot_id=limbe.id,
            truck_id=other.truck.id,
            compartment_id=other.compartments[1].id,
            trip_id=other.trip.id,
        ),
    )
    await service.settle_on_board(
        db,
        scenario.truck.id,
        OnBoardOutcome.TRANSFER,
        at(14),
        compartment_ids=[scenario.compartments[1].id],
        to_truck_id=other.truck.id,
        to_compartments={scenario.compartments[1].id: other.compartments[0].id},
    )
    await check("transbordement")
    # Retour en cuve (dans un autre dépôt) et perte.
    await service.settle_on_board(
        db,
        scenario.truck.id,
        OnBoardOutcome.RETURN,
        at(15),
        compartment_ids=[scenario.compartments[0].id],
        depot_id=limbe.id,
    )
    await service.settle_on_board(db, scenario.truck.id, OnBoardOutcome.LOSS, at(15), reason="Fuite vanne")
    await check("retour et perte")
    # Garder à bord : aucun mouvement.
    assert await service.settle_on_board(db, other.truck.id, OnBoardOutcome.KEEP, at(18)) == []

    # Jour J+1 : inventaire avec écart, livraison du produit gardé à bord, annulation d'une erreur.
    day2 = scenario.plan.day.replace(day=13)
    _, variance = await service.record_count(
        db, scenario.depot.id, super_id, Decimal(45_000), at(5, day=day2)
    )
    assert variance == Decimal(-900)  # 60 000 + 5 900 − 20 000 = 45 900 calculé
    delivered = await service.record_movement(
        db,
        MovementIn(
            kind=StockMovementKind.DELIVERY,
            product_id=super_id,
            volume_l=Decimal(9_000),
            occurred_at=at(9, day=day2),
            truck_id=other.truck.id,
            compartment_id=other.compartments[0].id,
            station_id=scenario.stations[1].id,
        ),
    )
    await service.cancel_movement(db, delivered, "Volume mal saisi")
    await service.record_movement(
        db,
        MovementIn(
            kind=StockMovementKind.DELIVERY,
            product_id=super_id,
            volume_l=Decimal(8_000),
            occurred_at=at(9, day=day2),
            truck_id=other.truck.id,
            compartment_id=other.compartments[0].id,
            station_id=scenario.stations[1].id,
        ),
    )
    await check("jour J+1")
    kinds = {r.kind for r in (await db.execute(select(StockMovement))).scalars()}
    assert kinds == set(StockMovementKind)  # toutes les natures sont couvertes


# ── RS-07 : déplaçable projeté ───────────────────────────────────────────────


async def test_RS_07_projection_deduit_les_chargements_planifies_non_realises(db, scenario):
    depot, product = scenario.depot.id, scenario.products["SUPER"].id
    assert await service.projected_movable(db, depot, product, at(12)) is None  # aucun inventaire
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await service.plan_receipt(db, depot, product, Decimal(4_000), at(11))

    # Tournée du plan publié : 20 000 L de Super à charger à partir de 05:00.
    assert await service.projected_movable(db, depot, product, at(4)) == Decimal(50_000)
    assert await service.projected_movable(db, depot, product, at(12)) == Decimal(34_000)
    # La lignée contrôlée est exclue.
    excluded = await service.projected_movable(
        db, depot, product, at(12), exclude_plan_ids={scenario.plan.id}
    )
    assert excluded == Decimal(54_000)

    # Une fois chargée, la tournée ne compte plus : son volume a quitté le déplaçable.
    from app.loading.models import Loading

    db.add(Loading(trip_id=scenario.trip.id, depot_id=depot, lines=[]))
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    await load(db, scenario, 1, "SUPER", 10_000, hour=7)
    assert await service.projected_movable(db, depot, product, at(12)) == Decimal(34_000)


async def test_RS_07_plan_d_un_jour_anterieur_jamais_charge_abandonne(db, scenario):
    """Question V1-9 (intégration V2) : une tournée publiée d'un jour antérieur au dernier inventaire, jamais
    chargée, est abandonnée — son produit est dans l'inventaire, elle ne pèse plus sur la projection."""
    from datetime import timedelta

    from tests.integration.loading.factory import DAY

    depot, product = scenario.depot.id, scenario.products["SUPER"].id
    await count(db, scenario, "SUPER", 50_000, hour=3)
    later = DAY + timedelta(days=1)
    assert await service.projected_movable(db, depot, product, at(12, day=later)) == Decimal(30_000)
    await count(db, scenario, "SUPER", 50_000, hour=3, day=later)  # inventaire du lendemain
    assert await service.projected_movable(db, depot, product, at(12, day=later)) == Decimal(50_000)


async def test_RS_07_tournee_sans_chargement_au_depot_non_deduite(db, scenario):
    """Une tournée de transbordement (RP-02) ne charge pas au dépôt : ses lignes décrivent du produit déjà à
    bord, elles ne sont pas déduites du déplaçable."""
    depot, product = scenario.depot.id, scenario.products["SUPER"].id
    await count(db, scenario, "SUPER", 50_000, hour=3)
    scenario.trip.loads_at_depot = False
    await db.flush()
    assert await service.projected_movable(db, depot, product, at(12)) == Decimal(50_000)


async def test_RS_07_plan_non_publie_ignore(db, products):
    draft = await make_trip_scenario(db, products, plan_status=PlanStatus.DRAFT)
    product = products["SUPER"].id
    await service.record_count(db, draft.depot.id, product, Decimal(50_000), at(3))
    assert await service.projected_movable(db, draft.depot.id, product, at(12)) == Decimal(50_000)


# ── RS-10, RS-11, RS-12 : produit à bord ─────────────────────────────────────


async def test_RS_10_produit_a_bord_non_solde_apres_la_tournee(db, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    await service.record_movement(
        db,
        _remove(
            scenario, StockMovementKind.DELIVERY, 0, "SUPER", 7_000, 9, station_id=scenario.stations[0].id
        ),
    )
    scenario.trip.status = TripStatus.IN_PROGRESS
    await db.flush()
    [line] = await service.on_board(db, at(12), truck_id=scenario.truck.id)
    assert line.volume_l == Decimal(3_000) and not line.unsettled
    assert (
        line.origin_depot_id == scenario.depot.id and line.since == at(7) and line.trip_id == scenario.trip.id
    )

    scenario.trip.status = TripStatus.COMPLETED
    await db.flush()
    [line] = await service.on_board(db, at(12))
    assert line.unsettled  # RS-12 : alerte jusqu'à l'issue

    # Garder à bord lève l'alerte jusqu'à la tournée suivante.
    await service.settle_on_board(db, scenario.truck.id, OnBoardOutcome.KEEP, at(13))
    [line] = await service.on_board(db, at(14))
    assert not line.unsettled and line.volume_l == Decimal(3_000)
    assert (await service.on_board(db, at(12, 30)))[0].unsettled  # avant la décision


async def test_RS_11_retour_en_cuve_dans_un_autre_depot(db, scenario):
    limbe = await _second_depot(db)
    product = scenario.products["SUPER"].id
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await service.record_count(db, limbe.id, product, Decimal(1_000), at(3))
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)

    [movement_id] = await service.settle_on_board(
        db, scenario.truck.id, OnBoardOutcome.RETURN, at(15), depot_id=limbe.id
    )

    movement = await db.get(StockMovement, movement_id)
    assert movement.kind == StockMovementKind.RETURN and movement.origin_depot_id == scenario.depot.id
    origin = await service.depot_stock(db, scenario.depot.id, product, at(16))
    destination = await service.depot_stock(db, limbe.id, product, at(16))
    assert (origin.movable_l, origin.in_transit_l) == (Decimal(40_000), 0)
    assert destination.movable_l == Decimal(11_000)
    assert await service.on_board(db, at(16)) == []
    with pytest.raises(ConflictError):
        await service.settle_on_board(db, scenario.truck.id, OnBoardOutcome.RETURN, at(17), depot_id=limbe.id)


async def test_RS_11_perte_motif_obligatoire(db, scenario):
    await count(db, scenario, "GASOIL", 10_000, hour=3)
    await load(db, scenario, 2, "GASOIL", 5_000, hour=7)
    with pytest.raises(ValidationAppError):
        await service.settle_on_board(db, scenario.truck.id, OnBoardOutcome.LOSS, at(15))
    [movement_id] = await service.settle_on_board(
        db, scenario.truck.id, OnBoardOutcome.LOSS, at(15), reason="Accident"
    )
    assert (await db.get(StockMovement, movement_id)).reason == "Accident"
    assert await service.conservation_gap(db, scenario.products["GASOIL"].id, at(16)) == 0


async def test_RS_11_transbordement_garde_le_depot_d_origine(db, products, scenario):
    other = await make_trip_scenario(db, products, suffix="-B", depot=await _second_depot(db))
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await load(db, scenario, 0, "SUPER", 6_000, hour=7)
    await service.settle_on_board(
        db,
        scenario.truck.id,
        OnBoardOutcome.TRANSFER,
        at(10),
        to_truck_id=other.truck.id,
        to_compartments={scenario.compartments[0].id: other.compartments[1].id},
    )
    [line] = await service.on_board(db, at(11))
    assert line.truck_id == other.truck.id and line.compartment_id == other.compartments[1].id
    assert line.origin_depot_id == scenario.depot.id  # pas le dépôt de rattachement du camion receveur
    view = await service.depot_stock(db, scenario.depot.id, products["SUPER"].id, at(11))
    assert view.in_transit_l == Decimal(6_000)


async def test_RS_11_transbordement_compartiment_incompatible(db, products, scenario):
    other = await make_trip_scenario(db, products, suffix="-B", depot=scenario.depot)
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await count(db, scenario, "GASOIL", 50_000, hour=3)
    await load(db, scenario, 0, "SUPER", 6_000, hour=7)
    await service.record_movement(
        db,
        MovementIn(
            kind=StockMovementKind.LOADING,
            product_id=products["GASOIL"].id,
            volume_l=Decimal(1_000),
            occurred_at=at(7),
            depot_id=scenario.depot.id,
            truck_id=other.truck.id,
            compartment_id=other.compartments[0].id,
        ),
    )
    move = {scenario.compartments[0].id: other.compartments[0].id}
    # RM-06 : le compartiment receveur contient un autre produit.
    with pytest.raises(RuleViolationError) as error:
        await service.settle_on_board(
            db,
            scenario.truck.id,
            OnBoardOutcome.TRANSFER,
            at(10),
            to_truck_id=other.truck.id,
            to_compartments=move,
        )
    assert error.value.details[0]["rule_code"] == "RM-06"
    # RM-05 : capacité utile (5 500 × 98 % = 5 390 L) dépassée.
    with pytest.raises(RuleViolationError) as error:
        await service.settle_on_board(
            db,
            scenario.truck.id,
            OnBoardOutcome.TRANSFER,
            at(10),
            to_truck_id=other.truck.id,
            to_compartments={scenario.compartments[0].id: other.compartments[2].id},
        )
    assert error.value.details[0]["rule_code"] == "RM-05"
    # RM-07 : produit non autorisé dans le compartiment receveur.
    other.compartments[1].allowed_product_ids = [products["GASOIL"].id]
    await db.flush()
    with pytest.raises(RuleViolationError) as error:
        await service.settle_on_board(
            db,
            scenario.truck.id,
            OnBoardOutcome.TRANSFER,
            at(10),
            to_truck_id=other.truck.id,
            to_compartments={scenario.compartments[0].id: other.compartments[1].id},
        )
    assert error.value.details[0]["rule_code"] == "RM-07"
    # Transbordement sans compartiment destinataire.
    with pytest.raises(ValidationAppError):
        await service.settle_on_board(
            db, scenario.truck.id, OnBoardOutcome.TRANSFER, at(10), to_truck_id=other.truck.id
        )


async def test_RS_06_prelevement_superieur_au_transit_refuse(db, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await load(db, scenario, 0, "SUPER", 5_000, hour=7)
    with pytest.raises(RuleViolationError) as error:
        await service.record_movement(
            db,
            _remove(
                scenario, StockMovementKind.DELIVERY, 0, "SUPER", 6_000, 9, station_id=scenario.stations[0].id
            ),
        )
    assert error.value.details[0]["rule_code"] == "RS-06"
    # Prélèvement avant le chargement : refusé aussi.
    with pytest.raises(RuleViolationError):
        await service.record_movement(
            db, _remove(scenario, StockMovementKind.LOSS, 0, "SUPER", 100, 6, reason="x")
        )


async def test_RM_06_chargement_dans_un_compartiment_contenant_un_autre_produit(db, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await count(db, scenario, "GASOIL", 50_000, hour=3)
    await load(db, scenario, 0, "SUPER", 3_000, hour=7)
    with pytest.raises(RuleViolationError) as error:
        await load(db, scenario, 0, "GASOIL", 3_000, hour=8)
    assert error.value.details[0]["rule_code"] == "RM-06"
    await load(db, scenario, 0, "SUPER", 2_000, hour=8)  # complément du même produit (RJ-03)


async def test_mouvement_incomplet_ou_volume_nul_refuse(db, scenario):
    with pytest.raises(ValidationAppError):
        await service.record_movement(
            db,
            _remove(scenario, StockMovementKind.LOSS, 0, "SUPER", 100, 9),  # motif manquant
        )
    with pytest.raises(ValidationAppError):
        await service.record_movement(
            db,
            _remove(
                scenario, StockMovementKind.DELIVERY, 0, "SUPER", 0, 9, station_id=scenario.stations[0].id
            ),
        )


# ── Livraison saisie sur un arrêt ────────────────────────────────────────────


async def _depart(client, headers, scenario):
    response = await client.post(
        f"/trips/{scenario.trip.id}/loading", json=scenario.loading_payload(), headers=headers
    )
    assert response.status_code == 200, response.text
    for status in ("at_depot", "loaded", "in_progress"):
        response = await client.put(
            f"/trips/{scenario.trip.id}/status", json={"status": status}, headers=headers
        )
        assert response.status_code == 200, response.text


async def _deliveries(db):
    return (
        (
            await db.execute(
                select(StockMovement).where(
                    StockMovement.kind == StockMovementKind.DELIVERY,
                    StockMovement.status == StockMovementStatus.DONE,
                )
            )
        )
        .scalars()
        .all()
    )


async def test_RS_10_livraison_de_l_arret_sort_du_transit(client, db, auth_headers, scenario):
    headers = await auth_headers("fleet")
    await count(db, scenario, "SUPER", 50_000, hour=3)
    await count(db, scenario, "GASOIL", 50_000, hour=3)
    await _depart(client, headers, scenario)
    stop = scenario.stops[1]  # Super 10 000 L

    body = {
        "actual_arrival_at": "2027-01-12T09:45:00Z",
        "deliveries": [{"order_id": str(stop.deliveries[0].order_id), "actual_l": 12_000}],
    }
    response = await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text
    rows = await _deliveries(db)
    # Prélevé dans les compartiments de Super, par position : 10 000 dans le 1, 2 000 dans le 2.
    by_compartment = {r.compartment_id: r.volume_l for r in rows}
    assert by_compartment == {scenario.compartments[0].id: 10_000, scenario.compartments[1].id: 2_000}
    assert {r.station_id for r in rows} == {stop.station_id}

    # Ressaisie : annule et remplace.
    body["deliveries"][0]["actual_l"] = 10_500
    response = await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert sorted(r.volume_l for r in await _deliveries(db)) == [Decimal(500), Decimal(10_000)]
    assert await service.conservation_gap(db, scenario.products["SUPER"].id, at(23)) == 0


async def test_RS_05_arret_saute_apres_saisie_annule_les_livraisons(client, db, auth_headers, scenario):
    headers = await auth_headers("fleet")
    await _depart(client, headers, scenario)
    stop = scenario.stops[0]  # Super 10 000 L et Gasoil 5 000 L
    body = {
        "actual_arrival_at": "2027-01-12T09:00:00Z",
        "deliveries": [{"order_id": str(d.order_id), "actual_l": 1_000} for d in stop.deliveries],
    }
    response = await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text
    rows = await _deliveries(db)
    assert {(r.compartment_id, r.volume_l) for r in rows} == {
        (scenario.compartments[0].id, Decimal(1_000)),
        (scenario.compartments[2].id, Decimal(1_000)),
    }
    response = await client.put(
        f"/stops/{stop.id}/delivery",
        json={"skip_reason": "Station fermée", "actual_arrival_at": "2027-01-12T09:00:00Z"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert await _deliveries(db) == []
    assert all(r.status == StockMovementStatus.CANCELLED for r in rows)


async def test_livraison_superieure_au_produit_a_bord_jamais_refusee(client, db, auth_headers, scenario):
    headers = await auth_headers("fleet")
    await _depart(client, headers, scenario)
    stop = scenario.stops[1]
    body = {
        "actual_arrival_at": "2027-01-12T09:45:00Z",
        "deliveries": [{"order_id": str(stop.deliveries[0].order_id), "actual_l": 25_000}],
    }
    response = await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text
    rows = await _deliveries(db)
    assert sum(r.volume_l for r in rows) == Decimal(20_000)
    assert any(r.refs.get("uncovered_l") == "5000.00" for r in rows)


# ── Alertes ──────────────────────────────────────────────────────────────────


async def test_RS_02_alerte_stock_variance_au_dela_du_seuil(db, scenario):
    from app.admin.models import Setting

    await count(db, scenario, "SUPER", 50_000, hour=3)
    await count(db, scenario, "SUPER", 49_600, hour=6)  # −0,8 % : sous le seuil par défaut (1 %)
    await count(db, scenario, "GASOIL", 10_000, hour=3)
    await count(db, scenario, "GASOIL", 9_000, hour=6)  # −10 %
    alerts = await service.stock_alerts(db, scenario.plan.day)
    assert [(a["code"], a["payload"]["variance_l"]) for a in alerts] == [("stock_variance", -1_000.0)]
    assert alerts[0]["source"] == "stock" and "GASOIL" in alerts[0]["message"]

    db.add(Setting(key="stock_variance_alert_pct", value=0.5))
    await db.flush()
    assert len(await service.stock_alerts(db, scenario.plan.day)) == 2
    assert await service.stock_alerts(db, scenario.plan.day.replace(day=13)) == []


async def test_alerte_receipt_overdue(db, scenario):
    from datetime import timedelta

    from app.core.time import to_local, utcnow

    product = scenario.products["SUPER"].id
    late = utcnow() - timedelta(hours=2)
    soon = utcnow() + timedelta(hours=2)
    overdue = await service.plan_receipt(db, scenario.depot.id, product, Decimal(5_000), late)
    await service.plan_receipt(db, scenario.depot.id, product, Decimal(5_000), soon)
    today = to_local(utcnow()).date()

    alerts = await service.stock_alerts(db, today + timedelta(days=1))
    assert [(a["code"], a["payload"]["movement_id"]) for a in alerts] == [
        ("receipt_overdue", str(overdue.id))
    ]
    await service.confirm_receipt(db, overdue.id, Decimal(5_000), late)
    assert await service.stock_alerts(db, today + timedelta(days=1)) == []


async def test_RS_05_ressaisie_d_une_version_a_l_autre_du_plan(client, db, auth_headers, scenario):
    """Le bon et la livraison ressaisis sur la nouvelle version annulent ceux de la version précédente."""
    from app.core.enums import PlanStatus as PS
    from app.planning import versions
    from app.planning.checking import load_plan

    headers = await auth_headers("fleet")
    await _depart(client, headers, scenario)
    stop = scenario.stops[1]
    body = {
        "actual_arrival_at": "2027-01-12T09:45:00Z",
        "deliveries": [{"order_id": str(stop.deliveries[0].order_id), "actual_l": 3_000}],
    }
    assert (await client.put(f"/stops/{stop.id}/delivery", json=body, headers=headers)).status_code == 200

    plan = await load_plan(db, scenario.plan.id)
    copy, ids = await versions.create_version(db, plan, reason="panne")
    plan.status, copy.status = PS.ARCHIVED, PS.PUBLISHED
    await db.flush()
    new_stop = ids.stops[stop.id]
    body["deliveries"][0]["actual_l"] = 2_500
    response = await client.put(f"/stops/{new_stop}/delivery", json=body, headers=headers)
    assert response.status_code == 200, response.text

    rows = await _deliveries(db)
    assert [(r.volume_l, r.trip_id) for r in rows] == [(Decimal(2_500), ids.trips[scenario.trip.id])]
    loadings = (
        (
            await db.execute(
                select(StockMovement).where(
                    StockMovement.kind == StockMovementKind.LOADING,
                    StockMovement.status == StockMovementStatus.DONE,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(loadings) == 3  # le bon recopié dans la nouvelle version ne crée pas de mouvement
    assert await service.conservation_gap(db, scenario.products["SUPER"].id, at(23)) == 0
