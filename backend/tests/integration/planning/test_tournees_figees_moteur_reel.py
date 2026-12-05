"""Tournées figées des autres plans publiés du jour (L5-34), de bout en bout avec le VRAI moteur.

Premier plan calculé puis publié, nouvelles commandes, second calcul (puis recalcul) du jour : le
second plan ne réserve ni camion ni chauffeur sur un créneau du premier (RM-02), respecte les
chargements cumulés (RM-14) et la durée de service cumulée (RM-11), sans violation bloquante ; les
tournées du premier plan ne sont ni modifiées, ni recopiées, ni comptées dans les métriques du second.
"""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from app.core.enums import OrderPriority, OrderStatus, Severity
from app.orders.models import Order
from app.planning import mapping, service
from app.planning.checking import load_plan
from app.planning.models import Trip

FAST = {"solver_time_limit_s": 5, "solver_no_improvement_s": 2}


def _snapshot(plan) -> dict:
    return {
        str(t.id): (
            t.seq,
            t.truck_id,
            t.driver_id,
            t.planned_start_at,
            t.planned_return_at,
            [
                (s.station_id, s.planned_arrival_at, sorted(float(d.planned_l) for d in s.deliveries))
                for s in t.stops
            ],
            sorted(float(x.planned_l) for x in t.compartment_loads),
        )
        for t in plan.trips
    }


def _overlap(a, b) -> bool:
    return a.planned_start_at < b.planned_return_at and b.planned_start_at < a.planned_return_at


async def _new_orders(db, world, spec) -> list[Order]:
    rows = [
        Order(
            day=world.day,
            station_id=world.stations[station].id,
            product_id=world.products[product].id,
            requested_l=Decimal(volume),
            priority=OrderPriority.NORMAL,
            status=OrderStatus.CONFIRMED,
        )
        for station, product, volume in spec
    ]
    db.add_all(rows)
    await db.flush()
    return rows


def _assert_compatible(first, second, max_loadings: int, max_service_s: int) -> None:
    """RM-02, RM-11, RM-14 sur l'ensemble des deux plans, recalculés ici indépendamment des règles."""
    for own in second.trips:
        assert own.seq < mapping.FOREIGN_SEQ_BASE
        for other in first.trips:
            if own.truck_id == other.truck_id or (own.driver_id and own.driver_id == other.driver_id):
                assert not _overlap(own, other), "RM-02 : créneau du premier plan réservé"
    loadings: dict = defaultdict(int)
    service_s: dict = defaultdict(int)
    for trip in [*first.trips, *second.trips]:
        loadings[(trip.truck_id, trip.depot_id)] += 1
        if trip.driver_id:
            service_s[trip.driver_id] += int(
                (trip.planned_return_at - trip.planned_depart_at).total_seconds()
            )
    assert max(loadings.values()) <= max_loadings, "RM-14"
    assert max(service_s.values()) <= max_service_s, "RM-11"
    blocking = [v for v in second.violations if v.severity == Severity.BLOCKING]
    assert blocking == [], [(v.rule_code, v.message) for v in blocking]


async def test_RM_02_RM_11_RM_14_second_calcul_reel_apres_un_plan_publie(db, world, dispatcher):
    first = await service.run_compute(db, world.day, params_override=FAST)
    await service.publish_plan(db, first.id)
    first = await load_plan(db, first.id)
    before = _snapshot(first)
    assert len(first.trips) >= 1

    extra = await _new_orders(db, world, [("ST-02", "SUPER", 7000), ("ST-03", "GASOIL", 6000)])
    second = await service.run_compute(db, world.day, params_override=FAST)
    second = await load_plan(db, second.id)

    # Le premier plan n'a pas bougé ; ses tournées ne sont pas recopiées dans le second.
    assert _snapshot(await load_plan(db, first.id)) == before
    rows = (await db.execute(select(Trip).where(Trip.plan_id == second.id))).scalars().all()
    assert {str(t.id) for t in rows}.isdisjoint(before)
    assert len(rows) == len(second.trips)
    served = {d.order_id for t in second.trips for s in t.stops for d in s.deliveries}
    assert served <= {o.id for o in extra}
    assert served | {u.order_id for u in second.unserved} == {o.id for o in extra}

    _assert_compatible(first, second, max_loadings=2, max_service_s=11 * 3600)

    # Les métriques du second plan ne comptent que ses propres tournées.
    metrics = second.metrics
    assert metrics["trips_count"] == len(second.trips)
    assert metrics["locked_trips_count"] == 0
    assert metrics["total_distance_km"] == round(sum(t.distance_m for t in second.trips) / 1000, 3)
    assert metrics["trucks_used"] == len({t.truck_id for t in second.trips})

    # Recalcul du second plan : les tournées du premier restent figées et hors du plan.
    recomputed = await service.run_recompute(db, second.id, params_override=FAST)
    recomputed = await load_plan(db, recomputed.id)
    assert _snapshot(await load_plan(db, first.id)) == before
    _assert_compatible(first, recomputed, max_loadings=2, max_service_s=11 * 3600)
    assert recomputed.metrics["locked_trips_count"] == 0


async def test_RM_14_second_calcul_reel_camions_a_leur_limite(db, world, dispatcher):
    """Un seul chargement par camion et par jour : après un premier plan qui mobilise les deux camions,
    le second calcul ne peut rien planifier, sans échec ni violation bloquante."""
    world.depot.max_loadings_per_truck_day = 1
    await db.flush()
    first = await service.run_compute(db, world.day, params_override=FAST)
    first = await load_plan(db, first.id)
    # 38 000 L commandés, 30 000 L par camion et un chargement chacun : les deux camions sont pris.
    assert len({t.truck_id for t in first.trips}) == 2
    await service.publish_plan(db, first.id)
    await _new_orders(db, world, [("ST-01", "SUPER", 3000)])
    second = await load_plan(db, (await service.run_compute(db, world.day, params_override=FAST)).id)
    assert second.trips == []
    assert [u.reason_code for u in second.unserved] == ["no_truck"]
    assert [v for v in second.violations if v.severity == Severity.BLOCKING] == []
