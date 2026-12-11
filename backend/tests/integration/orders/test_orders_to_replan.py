"""Commandes à replanifier (RJ-04, lot V5) : non servies, reportées, reliquats non livrés d'un jour
antérieur, reprises sur une nouvelle date ; une urgente garde sa priorité."""

from datetime import timedelta
from decimal import Decimal

from app.core.enums import (
    ImportKind,
    OrderPriority,
    OrderSource,
    OrderStatus,
    PlanKind,
    PlanStatus,
    StopStatus,
)
from app.orders import service
from app.planning import service as planning_service
from app.planning.models import Plan, Stop, StopDelivery, Trip
from tests.integration.orders.factories import (
    DAY,
    make_depot,
    make_driver,
    make_order,
    make_station,
    make_truck,
)
from tests.integration.orders.test_orders_reference_remainder import _batch

S = OrderStatus
J, J1, J2 = DAY, DAY + timedelta(days=1), DAY + timedelta(days=2)


async def _published_stop(db, order, planned_l, actual_l, status, n):
    """Plan calculé publié du jour J : une tournée, un arrêt pour `order`."""
    depot = await make_depot(db, f"DEP-{n}")
    truck = await make_truck(db, f"LT-00{n}-ZZ")
    driver = await make_driver(db, f"Chauffeur {n}")
    plan = Plan(day=J, kind=PlanKind.COMPUTED, status=PlanStatus.PUBLISHED)
    trip = Trip(seq=1, truck_id=truck.id, driver_id=driver.id, depot_id=depot.id)
    stop = Stop(seq=1, station_id=order.station_id, status=status)
    stop.deliveries.append(
        StopDelivery(
            order_id=order.id,
            product_id=order.product_id,
            planned_l=Decimal(str(planned_l)),
            actual_l=None if actual_l is None else Decimal(str(actual_l)),
        )
    )
    trip.stops.append(stop)
    plan.trips.append(trip)
    db.add(plan)
    await db.commit()


async def _world(db, products):
    super_, gasoil = products["SUPER"], products["GASOIL"]
    station = await make_station(db, "ST-001", tanks={super_: (40000, 2000), gasoil: (40000, 2000)})
    other = await make_station(db, "ST-002", tanks={super_: (40000, 2000)})
    orders = {
        "not_served": await make_order(db, station, super_, status=S.CONFIRMED, requested_l=8000),
        "urgent": await make_order(
            db, other, super_, status=S.CONFIRMED, requested_l=5000, priority=OrderPriority.URGENT
        ),
        "postponed": await make_order(db, station, gasoil, status=S.POSTPONED, requested_l=7000),
        "partial": await make_order(db, other, super_, status=S.CONFIRMED, requested_l=6000),
        "delivered": await make_order(db, station, super_, status=S.DELIVERED, requested_l=4000),
        "draft": await make_order(db, station, super_, status=S.DRAFT, requested_l=4000),
        "cancelled": await make_order(db, station, super_, status=S.CANCELLED, requested_l=4000),
        "planned_elsewhere": await make_order(db, other, gasoil, status=S.CONFIRMED, requested_l=3000),
        "tomorrow": await make_order(db, station, gasoil, status=S.CONFIRMED, requested_l=3000, day=J1),
    }
    # Livraison partielle le jour J : 3 500 L livrés sur 6 000 L (reliquat 2 500 L). L'autre commande
    # confirmée est entièrement engagée dans un plan publié : rien à replanifier.
    await _published_stop(db, orders["partial"], 6000, 3500, StopStatus.DELIVERED, 1)
    await _published_stop(db, orders["planned_elsewhere"], 3000, None, StopStatus.PENDING, 2)
    reference = await make_order(db, station, super_, status=S.POSTPONED, requested_l=1000)
    batch = await _batch(db, ImportKind.REFERENCE_DAY)
    reference.source, reference.import_batch_id = OrderSource.IMPORT, batch.id
    await db.commit()
    return orders


async def test_RJ_04_commandes_a_replanifier_le_lendemain(client, db, auth_headers, products):
    orders = await _world(db, products)
    headers = await auth_headers("manager")

    response = await client.get("/orders/to-replan", params={"day": J1.isoformat()}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    rows = {item["id"]: item for item in body["items"]}
    expected = {orders[k].id for k in ("urgent", "not_served", "postponed", "partial")}
    assert set(rows) == {str(oid) for oid in expected} and body["total"] == 4
    # L'urgente en tête de liste (RJ-04 : une urgente reportée garde sa priorité).
    assert body["items"][0]["id"] == str(orders["urgent"].id)
    assert body["items"][0]["priority"] == "urgent"

    def row(key):
        return rows[str(orders[key].id)]

    assert (row("not_served")["reason"], row("not_served")["reason_label"]) == ("not_served", "Non servie")
    assert (row("postponed")["reason"], row("postponed")["reason_label"]) == ("postponed", "Reportée")
    assert (row("partial")["reason"], row("partial")["reason_label"]) == ("remainder", "Reliquat non livré")
    assert (row("partial")["remaining_l"], row("partial")["delivered_l"]) == (2500.0, 3500.0)
    assert row("postponed")["remaining_l"] == 7000.0  # reportée : tout reste à servir
    for item in body["items"]:
        assert (item["origin_day"], item["age_days"], item["day"]) == (J.isoformat(), 1, J.isoformat())

    # Deux jours plus tard, l'ancienneté a augmenté ; le jour même, rien n'est « à replanifier ».
    later = (await client.get("/orders/to-replan", params={"day": J2.isoformat()}, headers=headers)).json()
    ages = {item["id"]: item["age_days"] for item in later["items"]}
    assert ages.pop(str(orders["tomorrow"].id)) == 1  # commande de J+1 non servie
    assert set(ages.values()) == {2}
    same_day = (await client.get("/orders/to-replan", params={"day": J.isoformat()}, headers=headers)).json()
    assert same_day["total"] == 0
    paged = (
        await client.get("/orders/to-replan", params={"day": J1.isoformat(), "limit": 1}, headers=headers)
    ).json()
    assert (paged["total"], len(paged["items"])) == (4, 1)


async def test_RJ_04_commande_non_servie_reprise_le_lendemain_urgente_prioritaire(
    client, db, auth_headers, products
):
    orders = await _world(db, products)
    await make_depot(db)
    headers = await auth_headers("dispatcher")
    wanted = [orders[k].id for k in ("urgent", "not_served", "postponed", "partial", "delivered")]

    response = await client.post(
        "/orders/replan", json={"order_ids": [str(o) for o in wanted], "day": J1.isoformat()}, headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["day"], body["replanned"], body["failed"]) == (J1.isoformat(), 4, 1)
    results = {r["order_id"]: r for r in body["results"]}
    refused = results[str(orders["delivered"].id)]
    assert refused["ok"] is False and refused["error"]["code"] == "order_not_replannable"
    for key in ("urgent", "not_served", "postponed", "partial"):
        out = results[str(orders[key].id)]["order"]
        assert (out["day"], out["origin_day"], out["status"]) == (J1.isoformat(), J.isoformat(), "confirmed")
    assert results[str(orders["urgent"].id)]["order"]["priority"] == "urgent"

    # Les commandes reprises font partie des commandes du jour J+1 et ne sont plus « à replanifier ».
    day_orders = await client.get("/orders", params={"day": J1.isoformat()}, headers=headers)
    assert day_orders.json()["total"] == 5  # 4 reprises + celle du jour
    left = (await client.get("/orders/to-replan", params={"day": J1.isoformat()}, headers=headers)).json()
    assert left["total"] == 0

    # Le calcul du jour J+1 les reprend : l'urgente reste urgente, seul le reliquat non livré est
    # replanifié (pas de doublon avec RM-16), la commande reportée revient en entier.
    problem = await planning_service.build_problem(db, J1)
    by_id = {o.id: o for o in problem.orders}
    assert by_id[str(orders["urgent"].id)].priority == OrderPriority.URGENT
    assert by_id[str(orders["partial"].id)].requested_l == 2500.0
    assert by_id[str(orders["postponed"].id)].requested_l == 7000.0
    assert by_id[str(orders["not_served"].id)].requested_l == 8000.0
    assert str(orders["tomorrow"].id) in by_id

    # Non servie de nouveau en J+1 : proposée en J+2, toujours avec sa date d'origine J.
    again = (await client.get("/orders/to-replan", params={"day": J2.isoformat()}, headers=headers)).json()
    urgent = again["items"][0]
    assert urgent["id"] == str(orders["urgent"].id)
    assert (urgent["origin_day"], urgent["day"], urgent["age_days"]) == (J.isoformat(), J1.isoformat(), 2)

    # Rejouer la même reprise est sans effet ; une date antérieure est refusée.
    same = await client.post(
        "/orders/replan",
        json={"order_ids": [str(orders["urgent"].id)], "day": J1.isoformat()},
        headers=headers,
    )
    assert same.json()["replanned"] == 1
    back = await client.post(
        "/orders/replan",
        json={"order_ids": [str(orders["urgent"].id)], "day": J.isoformat()},
        headers=headers,
    )
    assert back.json()["results"][0]["error"]["code"] == "replan_day_before_order_day"


async def test_RJ_04_reprise_refusee(client, db, auth_headers, products):
    orders = await _world(db, products)
    headers = await auth_headers("dispatcher")
    ids = [orders[k].id for k in ("draft", "cancelled", "planned_elsewhere")]
    body = (
        await client.post(
            "/orders/replan",
            json={"order_ids": [str(o) for o in ids], "day": J1.isoformat()},
            headers=headers,
        )
    ).json()
    codes = [r["error"]["code"] for r in body["results"]]
    assert codes == ["order_not_replannable", "order_not_replannable", "nothing_to_replan"]
    empty = await client.post(
        "/orders/replan", json={"order_ids": [], "day": J1.isoformat()}, headers=headers
    )
    assert empty.status_code == 422
    forbidden = await client.post(
        "/orders/replan",
        json={"order_ids": [str(orders["urgent"].id)], "day": J1.isoformat()},
        headers=await auth_headers("manager"),
    )
    assert forbidden.status_code == 403
    # Rien n'a bougé.
    await db.refresh(orders["draft"])
    assert (orders["draft"].day, orders["draft"].origin_day) == (J, None)


async def test_RJ_04_candidats_service(db, products):
    orders = await _world(db, products)
    candidates = await service.orders_to_replan(db, J1)
    assert [c.order.id for c in candidates][0] == orders["urgent"].id
    assert {c.reason for c in candidates} == {"not_served", "postponed", "remainder"}
