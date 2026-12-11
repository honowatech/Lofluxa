"""F6.3 — produit indisponible au dépôt : déclaration (Supply), tournées impactées, résolution."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.availability.models import DailyDepotStock
from app.core.enums import OrderStatus, PlanStatus
from app.orders.models import Order
from app.planning.checking import load_plan
from app.planning.models import Plan
from app.stock import service as stock_service
from tests.integration.events.conftest import DAY, at
from tests.integration.events.helpers import advance, get_plan, record_loading, trip_by_seq


class FakeStock:
    """Doublure du module stock (lot V1, `app.stock.service`) : inventaires du déplaçable et réceptions
    prévues ; projection RS-07 = dernier inventaire + réceptions prévues jusqu'à l'heure demandée."""

    def __init__(self) -> None:
        self.counts: list[tuple] = []
        self.receipts: list[tuple] = []
        self.projections: list[tuple] = []

    def receipt(self, depot_id, product_id, when, volume) -> None:
        self.receipts.append((depot_id, product_id, when, Decimal(volume)))

    def _movable(self, depot_id, product_id) -> Decimal | None:
        found = [c for c in self.counts if c[0] == depot_id and c[1] == product_id]
        return found[-1][2] if found else None

    async def record_count(self, session, depot_id, product_id, movable_l, occurred_at):
        previous = self._movable(depot_id, product_id)
        self.counts.append((depot_id, product_id, Decimal(movable_l), occurred_at))
        return uuid.uuid4(), None if previous is None else Decimal(movable_l) - previous

    async def depot_stock(self, session, depot_id, product_id, when):
        movable = self._movable(depot_id, product_id)
        return stock_service.DepotStockView(
            depot_id, product_id, when, movable, Decimal(0), movable, None, None
        )

    async def projected_movable(self, session, depot_id, product_id, when, *, exclude_plan_ids=None):
        self.projections.append((depot_id, product_id, when, set(exclude_plan_ids or ())))
        movable = self._movable(depot_id, product_id)
        if movable is None:
            return None
        return movable + sum(
            (r[3] for r in self.receipts if r[0] == depot_id and r[1] == product_id and r[2] <= when),
            Decimal(0),
        )


@pytest.fixture
def fake_stock(monkeypatch, world, spare) -> FakeStock:
    fake = FakeStock()
    for code in ("SUPER", "GASOIL"):
        fake.counts.append((spare.depot2.id, world.products[code].id, Decimal(100000), None))
    for name in ("record_count", "depot_stock", "projected_movable"):
        monkeypatch.setattr(stock_service, name, getattr(fake, name))
    return fake


def _declare(world, code="GASOIL", liters=9000, **extra) -> dict:
    return {
        "depot_id": str(world.depot.id),
        "product_id": str(world.products[code].id),
        "new_available_l": liters,
        "day": DAY.isoformat(),
        **extra,
    }


async def _status(db, order) -> OrderStatus:
    return (await db.execute(select(Order.status).where(Order.id == order.id))).scalar_one()


async def _open_shortage(client, auth_headers, world, **kwargs) -> dict:
    response = await client.post(
        "/events/product-shortage", json=_declare(world, **kwargs), headers=await auth_headers("supply")
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_declaration_signale_les_tournees_impactees(client, db, auth_headers, world, published, spare):
    """Gasoil : 8 000 L sur la tournée 1 et 9 000 L sur la tournée 2. Le stock tombe à 9 000 L."""
    body = await _open_shortage(client, auth_headers, world, comment="Bac 3 hors service")
    assert body["status"] == "open" and body["depot_code"] == "SCDP-DLA" and body["product_code"] == "GASOIL"
    assert body["previous_available_l"] == 200000 and body["new_available_l"] == 9000
    assert body["loaded_l"] == 0 and body["remaining_l"] == 9000
    assert body["planned_unloaded_l"] == 17000 and body["shortfall_l"] == 8000

    assert [t["trip_seq"] for t in body["impacted_trips"]] == [2]  # la tournée 1 est encore couverte
    trip = body["impacted_trips"][0]
    assert (
        trip["truck_plate"] == "LT-002-BB" and trip["driver_name"] == "Biya" and trip["status"] == "planned"
    )
    assert (trip["planned_l"], trip["covered_l"], trip["shortfall_l"]) == (9000, 1000, 8000)
    assert trip["options"] == ["reduce", "postpone", "change_depot"]
    assert [(o["station_code"], o["planned_l"], o["requested_l"]) for o in trip["orders"]] == [
        ("ST-04", 9000, 9000)
    ]
    assert trip["orders"][0]["order_id"] == str(world.orders["o4"].id)
    assert trip["alternative_depots"] == [
        {
            "depot_id": str(spare.depot2.id),
            "code": "DEP-BON",
            "name": "Dépôt Bonabéri",
            "available_l": 100000,
            "planned_l": 0,
            "remaining_l": 100000,
            "sufficient": True,
        }
    ]

    # Le stock est historisé (la nouvelle saisie fait foi, l'ancienne est conservée).
    rows = (
        await db.execute(
            select(DailyDepotStock.available_l)
            .where(
                DailyDepotStock.depot_id == world.depot.id,
                DailyDepotStock.product_id == world.products["GASOIL"].id,
            )
            .order_by(DailyDepotStock.entered_at)
        )
    ).scalars()
    assert [float(v) for v in rows] == [200000, 9000]

    # Le plan publié n'est pas modifié par la déclaration.
    assert (await db.execute(select(func.count()).select_from(Plan))).scalar_one() == 1

    # Alerte lisible par Fleet et Supply : journal et tableau de bord.
    event = body["event"]
    assert event["type"] == "product_shortage" and event["actor_name"] == "Test supply"
    assert "GASOIL" in event["summary"] and "1 tournée(s) impactée(s)" in event["summary"]
    journal = await client.get(
        "/events", params={"day": DAY.isoformat()}, headers=await auth_headers("fleet")
    )
    assert event["id"] in [e["id"] for e in journal.json()["items"]]
    dashboard = await client.get(
        "/dashboard", params={"day": DAY.isoformat()}, headers=await auth_headers("fleet")
    )
    assert dashboard.status_code == 200, dashboard.text
    alert = next(a for a in dashboard.json()["alerts"] if a["source"] == "event")
    assert alert["code"] == "product_shortage" and alert["event_id"] == event["id"]
    assert alert["payload"]["new_available_l"] == 9000 and alert["payload"]["status"] == "open"
    assert alert["payload"]["impacted_trips"][0]["trip_seq"] == 2 and alert["payload"]["summary"]

    live = await client.get(f"/events/{event['id']}/impact", headers=await auth_headers("supply"))
    assert live.status_code == 200 and [t["trip_seq"] for t in live.json()["impacted_trips"]] == [2]


async def test_RS_08_saisie_inferieure_au_deja_charge_jamais_refusee(
    client, auth_headers, world, published, spare
):
    """RS-01 / RS-08 : la saisie est un inventaire du déplaçable, qui ne compte pas le produit déjà
    chargé. Une valeur inférieure au chargé n'est plus refusée (ancien `stock_below_loaded`)."""
    fleet = await auth_headers("fleet")
    trip1 = trip_by_seq(await get_plan(client, fleet, published.id), 1)
    await record_loading(client, fleet, trip1)
    await advance(client, fleet, trip1["id"], "at_depot", "loaded")

    # 5 000 L déplaçables, alors que 8 000 L sont déjà partis : saisie acceptée.
    body = await _open_shortage(client, auth_headers, world, liters=5000)
    assert body["loaded_l"] == 8000 and body["remaining_l"] == 5000 and body["planned_unloaded_l"] == 9000
    trip = body["impacted_trips"][0]
    assert (trip["trip_seq"], trip["covered_l"], trip["shortfall_l"]) == (2, 5000, 4000)
    assert "hors produit déjà chargé" in body["event"]["summary"]


async def test_stock_suffisant_aucune_tournee_impactee(client, auth_headers, world, published, spare):
    body = await _open_shortage(client, auth_headers, world, liters=50000)
    assert body["status"] == "no_impact" and body["impacted_trips"] == [] and body["shortfall_l"] == 0
    assert "Aucune tournée impactée" in body["event"]["summary"]
    trip2 = next(t for t in published.trips if t.seq == 2)
    response = await client.post(
        f"/events/{body['event']['id']}/resolve",
        json={"resolutions": [{"trip_id": str(trip2.id), "action": "postpone"}]},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 409 and response.json()["code"] == "shortage_not_open"


async def test_resolution_reduire(client, db, auth_headers, world, published, spare):
    shortage = await _open_shortage(client, auth_headers, world)
    trip_id = shortage["impacted_trips"][0]["trip_id"]
    response = await client.post(
        f"/events/{shortage['event']['id']}/resolve",
        json={"resolutions": [{"trip_id": trip_id, "action": "reduce"}]},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "resolved" and body["impacted_trips"] == []
    result = body["results"][0]
    assert result["plan_version"] == 2 and result["published"] is True and result["blocking_count"] == 0
    assert result["previous_plan_status"] == "archived"
    trip = trip_by_seq(result["plan"], 2)
    volumes = {d["product_code"]: d["planned_l"] for s in trip["stops"] for d in s["deliveries"]}
    assert volumes == {"GASOIL": 1000, "SUPER": 5000}  # réduit au stock restant, le super ne bouge pas
    # RM-16 : livraison partielle sous le seuil → avertissement, le reliquat reste à planifier.
    assert "RM-16" in {v["rule_code"] for v in result["violations"]}
    assert await _status(db, world.orders["o4"]) == OrderStatus.CONFIRMED
    assert await _status(db, world.orders["o5"]) == OrderStatus.PLANNED
    # L'ancienne version garde ses volumes.
    old = await load_plan(db, published.id)
    assert old.status == PlanStatus.ARCHIVED
    assert sorted(
        float(d.planned_l) for t in old.trips if t.seq == 2 for s in t.stops for d in s.deliveries
    ) == [5000, 9000]

    # L'alerte porte la décision ; la résolution est aussi journalisée comme modification du plan.
    payload = body["event"]["payload"]
    assert payload["status"] == "resolved" and payload["resolved_at"]
    assert payload["impacted_trips"][0]["resolution"]["action"] == "reduce"
    assert payload["impacted_trips"][0]["resolution"]["to_l"] == 1000
    journal = await client.get(
        "/events",
        params={"day": DAY.isoformat(), "type": "manual_edit"},
        headers=await auth_headers("supply"),
    )
    edit = next(e for e in journal.json()["items"] if e["action"] == "shortage_resolution")
    assert (
        "réduit de 9 000 L à 1 000 L" in edit["summary"]
        and edit["payload"]["shortage_event_id"] == body["event"]["id"]
    )


async def test_resolution_reduire_avec_volumes_choisis(client, auth_headers, world, published, spare):
    shortage = await _open_shortage(
        client, auth_headers, world, liters=13000
    )  # reste 5 000 L pour la tournée 2
    trip_id = shortage["impacted_trips"][0]["trip_id"]
    url = f"/events/{shortage['event']['id']}/resolve"
    headers = await auth_headers("dispatcher")
    order = str(world.orders["o4"].id)

    def body(liters, order_id=order):
        return {
            "resolutions": [
                {
                    "trip_id": trip_id,
                    "action": "reduce",
                    "deliveries": [{"order_id": order_id, "planned_l": liters}],
                }
            ]
        }

    assert (await client.post(url, json=body(9500), headers=headers)).status_code == 422  # augmentation
    assert (
        await client.post(url, json=body(100, str(world.orders["o5"].id)), headers=headers)
    ).status_code == 422
    response = await client.post(url, json=body(5000), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "resolved" and response.json()["results"][0]["published"] is True
    trip = trip_by_seq(response.json()["results"][0]["plan"], 2)
    assert {d["product_code"]: d["planned_l"] for s in trip["stops"] for d in s["deliveries"]}[
        "GASOIL"
    ] == 5000


async def test_resolution_reporter(client, db, auth_headers, world, published, spare):
    shortage = await _open_shortage(client, auth_headers, world)
    trip_id = shortage["impacted_trips"][0]["trip_id"]
    response = await client.post(
        f"/events/{shortage['event']['id']}/resolve",
        json={"resolutions": [{"trip_id": trip_id, "action": "postpone"}]},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "resolved"
    result = body["results"][0]
    assert result["published"] is True and result["blocking_count"] == 0
    trip = trip_by_seq(result["plan"], 2)
    assert [d["product_code"] for s in trip["stops"] for d in s["deliveries"]] == ["SUPER"]
    assert await _status(db, world.orders["o4"]) == OrderStatus.POSTPONED
    unserved = result["plan"]["unserved"]
    assert [(u["order_id"], u["reason_code"], u["order_status"]) for u in unserved] == [
        (str(world.orders["o4"].id), "depot_stock", "postponed")
    ]
    assert body["event"]["payload"]["impacted_trips"][0]["resolution"]["postponed_l"] == 9000


async def test_resolution_changer_de_depot(client, auth_headers, world, published, spare):
    shortage = await _open_shortage(client, auth_headers, world)
    trip_id = shortage["impacted_trips"][0]["trip_id"]
    url = f"/events/{shortage['event']['id']}/resolve"
    headers = await auth_headers("dispatcher")
    missing = await client.post(
        url, json={"resolutions": [{"trip_id": trip_id, "action": "change_depot"}]}, headers=headers
    )
    assert missing.status_code == 422
    same = {"resolutions": [{"trip_id": trip_id, "action": "change_depot", "depot_id": str(world.depot.id)}]}
    assert (await client.post(url, json=same, headers=headers)).status_code == 422

    response = await client.post(
        url,
        json={
            "resolutions": [{"trip_id": trip_id, "action": "change_depot", "depot_id": str(spare.depot2.id)}]
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "resolved" and body["results"][0]["published"] is True
    trip = trip_by_seq(body["results"][0]["plan"], 2)
    assert trip["depot_code"] == "DEP-BON" and trip["planned_l"] == 14000
    assert trip["distance_m"] > 0 and trip["stops"][0]["distance_from_prev_m"] > 0  # horaires recalculés
    assert trip_by_seq(body["results"][0]["plan"], 1)["depot_code"] == "SCDP-DLA"


async def test_resolution_en_plusieurs_fois_sur_la_meme_version(
    client, db, auth_headers, world, published, spare
):
    """Super : 16 000 L sur la tournée 1, 5 000 L sur la tournée 2 ; le stock tombe à 12 000 L."""
    shortage = await _open_shortage(client, auth_headers, world, code="SUPER", liters=12000)
    by_seq = {t["trip_seq"]: t for t in shortage["impacted_trips"]}
    assert (by_seq[1]["covered_l"], by_seq[1]["shortfall_l"]) == (12000, 4000)
    assert (by_seq[2]["covered_l"], by_seq[2]["options"]) == (0, ["postpone", "change_depot"])
    url = f"/events/{shortage['event']['id']}/resolve"
    headers = await auth_headers("dispatcher")

    nothing = await client.post(
        url, json={"resolutions": [{"trip_id": by_seq[2]["trip_id"], "action": "reduce"}]}, headers=headers
    )
    assert nothing.status_code == 422 and nothing.json()["code"] == "nothing_left_to_load"
    assert (await db.execute(select(func.count()).select_from(Plan))).scalar_one() == 1

    first = await client.post(
        url, json={"resolutions": [{"trip_id": by_seq[2]["trip_id"], "action": "postpone"}]}, headers=headers
    )
    assert first.status_code == 200, first.text
    body = first.json()
    # Il manque encore du super pour la tournée 1 : RM-08 bloque, la version 2 reste en brouillon.
    assert body["status"] == "open" and [t["trip_seq"] for t in body["impacted_trips"]] == [1]
    assert body["results"][0]["published"] is False and body["results"][0]["plan_status"] == "draft"
    assert "RM-08" in {
        v["rule_code"] for v in body["results"][0]["violations"] if v["severity"] == "blocking"
    }
    assert (await load_plan(db, published.id)).status == PlanStatus.PUBLISHED

    # Seconde décision avec l'identifiant de la tournée publiée : elle se poursuit sur le brouillon.
    second = await client.post(
        url,
        json={"resolutions": [{"trip_id": by_seq[1]["trip_id"], "action": "reduce"}], "publish": True},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["status"] == "resolved" and body["results"][0]["plan_version"] == 2
    assert body["results"][0]["published"] is True and body["results"][0]["version_created"] is False
    trip = trip_by_seq(body["results"][0]["plan"], 1)
    volumes = sorted(
        d["planned_l"] for s in trip["stops"] for d in s["deliveries"] if d["product_code"] == "SUPER"
    )
    assert volumes == [4500, 7500]  # réduction proportionnelle de 16 000 L à 12 000 L
    assert (await db.execute(select(func.count()).select_from(Plan))).scalar_one() == 2
    assert (await load_plan(db, published.id)).status == PlanStatus.ARCHIVED
    assert len(body["event"]["payload"]["resolutions"]) == 2
    assert all(t["resolution"] for t in body["event"]["payload"]["impacted_trips"])

    again = await client.post(
        url, json={"resolutions": [{"trip_id": by_seq[1]["trip_id"], "action": "postpone"}]}, headers=headers
    )
    assert again.status_code == 409 and again.json()["code"] == "shortage_not_open"


async def test_resolution_refusee_sur_une_tournee_non_concernee_ou_un_autre_evenement(
    client, auth_headers, world, published, spare
):
    shortage = await _open_shortage(client, auth_headers, world)
    headers = await auth_headers("dispatcher")
    url = f"/events/{shortage['event']['id']}/resolve"
    fleet = await auth_headers("fleet")
    trip2 = trip_by_seq(await get_plan(client, fleet, published.id), 2)
    await record_loading(client, fleet, trip2)
    loaded = await client.post(
        url, json={"resolutions": [{"trip_id": trip2["id"], "action": "postpone"}]}, headers=headers
    )
    assert loaded.status_code == 409 and loaded.json()["code"] == "trip_already_loaded"

    publish_event = (
        await client.get("/events", params={"day": DAY.isoformat(), "type": "publish"}, headers=headers)
    ).json()["items"][0]
    other = await client.post(
        f"/events/{publish_event['id']}/resolve",
        json={"resolutions": [{"trip_id": trip2["id"], "action": "postpone"}]},
        headers=headers,
    )
    assert other.status_code == 409 and other.json()["code"] == "event_not_resolvable"
    unknown = await client.post(
        "/events/00000000-0000-7000-8000-000000000000/resolve",
        json={"resolutions": [{"trip_id": trip2["id"], "action": "postpone"}]},
        headers=headers,
    )
    assert unknown.status_code == 404


@pytest.mark.parametrize(
    ("role", "declare", "resolve"),
    [
        ("supply", 200, 403),
        ("dispatcher", 403, 200),
        ("admin", 200, 200),
        ("fleet", 403, 403),
        ("manager", 403, 403),
    ],
)
async def test_roles_sur_la_penurie(client, auth_headers, world, published, spare, role, declare, resolve):
    headers = await auth_headers(role)
    response = await client.post("/events/product-shortage", json=_declare(world), headers=headers)
    assert response.status_code == declare, response.text
    shortage = await _open_shortage(client, auth_headers, world, liters=8500)
    trip_id = shortage["impacted_trips"][0]["trip_id"]
    response = await client.post(
        f"/events/{shortage['event']['id']}/resolve",
        json={"resolutions": [{"trip_id": trip_id, "action": "postpone"}]},
        headers=headers,
    )
    assert response.status_code == resolve, response.text


async def test_reduire_la_premiere_tournee_avant_de_traiter_la_seconde(
    client, db, auth_headers, world, published, spare
):
    """Ce que `/impact` annonce comme couvert est accordé par `/resolve`, quel que soit l'ordre :
    super à 12 000 L, tournée 1 couverte à 12 000 L sur 16 000, tournée 2 non couverte."""
    shortage = await _open_shortage(client, auth_headers, world, code="SUPER", liters=12000)
    headers = await auth_headers("dispatcher")
    event_id = shortage["event"]["id"]
    impact = (await client.get(f"/events/{event_id}/impact", headers=headers)).json()
    by_seq = {t["trip_seq"]: t for t in impact["impacted_trips"]}
    assert by_seq[1]["covered_l"] == 12000 and "reduce" in by_seq[1]["options"]
    assert by_seq[2]["covered_l"] == 0

    response = await client.post(
        f"/events/{event_id}/resolve",
        json={"resolutions": [{"trip_id": by_seq[1]["trip_id"], "action": "reduce"}]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    trip = trip_by_seq(body["results"][0]["plan"], 1)
    volumes = sorted(
        d["planned_l"] for s in trip["stops"] for d in s["deliveries"] if d["product_code"] == "SUPER"
    )
    assert volumes == [4500, 7500]  # 16 000 L ramenés aux 12 000 L annoncés
    # La tournée 2 reste à traiter : l'alerte reste ouverte, la version reste en brouillon (RM-08).
    assert body["status"] == "open" and [t["trip_seq"] for t in body["impacted_trips"]] == [2]
    assert body["impacted_trips"][0]["covered_l"] == 0 and body["results"][0]["published"] is False

    second = await client.post(
        f"/events/{event_id}/resolve",
        json={
            "resolutions": [{"trip_id": body["impacted_trips"][0]["trip_id"], "action": "postpone"}],
            "publish": True,
        },
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "resolved" and second.json()["results"][0]["published"] is True
    assert await _status(db, world.orders["o5"]) == OrderStatus.POSTPONED


async def test_heure_de_la_penurie_et_de_sa_resolution(client, auth_headers, world, published, spare):
    from tests.integration.events.conftest import at, iso

    shortage = await _open_shortage(client, auth_headers, world, occurred_at=iso(at(9, 15)))
    assert shortage["event"]["occurred_at"] == iso(at(9, 15))
    headers = await auth_headers("dispatcher")
    response = await client.post(
        f"/events/{shortage['event']['id']}/resolve",
        json={
            "resolutions": [{"trip_id": shortage["impacted_trips"][0]["trip_id"], "action": "postpone"}],
            "occurred_at": iso(at(9, 40)),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    journal = await client.get(
        "/events",
        params={"day": DAY.isoformat(), "type": ["manual_edit", "product_shortage"]},
        headers=headers,
    )
    times = {e["action"]: e["occurred_at"] for e in journal.json()["items"]}
    assert times["declared"] == iso(at(9, 15)) and times["shortage_resolution"] == iso(at(9, 40))


async def test_RM_08_penurie_apres_une_panne_le_produit_en_transit_hors_du_deplacable(
    client, auth_headers, world, published, spare, fake_stock
):
    """Panne juste après le chargement de la tournée 1 (gasoil 8 000 L), puis pénurie de gasoil.

    Addendum V2 (réponse à L10-26) : les 8 000 L chargés sont **en transit** dans le camion en panne
    (RS-10, RP-01) ; ils ne font plus partie du déplaçable, qui est ce que Supply saisit (RS-01). La
    tournée de remplacement, qui recharge au dépôt, et la tournée 2 attendent 17 000 L du déplaçable.
    """
    from tests.integration.events.helpers import start_trip

    headers = await auth_headers("dispatcher")
    trip1 = trip_by_seq(await get_plan(client, headers, published.id), 1)
    await start_trip(client, headers, trip1)
    breakdown = await client.post(
        "/events/truck-breakdown",
        json={"trip_id": trip1["id"], "replacement_truck_id": str(spare.truck.id)},
        headers=headers,
    )
    assert breakdown.status_code == 200, breakdown.text
    breakdown = breakdown.json()
    assert breakdown["published"] is True, breakdown["violations"]
    assert breakdown["kept_stop_ids"] == []  # rien de livré : la tournée d'origine est vide

    # Une saisie n'est jamais refusée (RS-08), même de 1 L.
    tiny = await _open_shortage(client, auth_headers, world, liters=1)
    assert tiny["status"] == "open" and tiny["shortfall_l"] == 16999

    # 10 000 L déplaçables : la tournée 2 (9 000 L) est couverte, le remplacement n'a plus que 1 000 L.
    body = await _open_shortage(client, auth_headers, world, liters=10000)
    assert fake_stock.counts[-1][2] == 10000  # inventaire enregistré par le module stock (RS-01)
    assert body["loaded_l"] == 8000  # information : le produit du camion en panne, en transit
    assert (
        body["remaining_l"] == 10000 and body["planned_unloaded_l"] == 17000 and body["shortfall_l"] == 7000
    )
    replacement = body["impacted_trips"]
    assert [(t["trip_id"], t["planned_l"], t["covered_l"], t["shortfall_l"]) for t in replacement] == [
        (breakdown["new_trip_id"], 8000, 1000, 7000)
    ]
    assert "8 000 L en transit ou livré" in body["event"]["summary"]

    # La tournée de remplacement réduite à 1 000 L : plus aucune tournée impactée, l'alerte est close.
    resolved = await client.post(
        f"/events/{body['event']['id']}/resolve",
        json={"resolutions": [{"trip_id": breakdown["new_trip_id"], "action": "reduce"}]},
        headers=headers,
    )
    assert resolved.status_code == 200, resolved.text
    resolved = resolved.json()
    assert resolved["status"] == "resolved" and resolved["impacted_trips"] == []
    assert resolved["event"]["payload"]["impacted_trips"][0]["resolution"]["to_l"] == 1000


async def _delay_trip2(db, published, hour: int) -> None:
    """La tournée 2 arrive au dépôt à `hour` h UTC (la tournée 1 reste à 05:00 UTC)."""
    trip2 = next(t for t in published.trips if t.seq == 2)
    trip2.planned_start_at = at(hour)
    await db.commit()


async def test_RS_08_reception_prevue_avant_le_chargement_couvre_la_tournee(
    client, db, auth_headers, world, published, spare, fake_stock
):
    """Déplaçable 9 000 L ; réception de 8 000 L prévue à 07:00 UTC, avant l'arrivée de la tournée 2
    (09:00 UTC) : la tournée 1 (8 000 L, 05:00) puis la tournée 2 (9 000 L) sont couvertes (RS-07)."""
    await _delay_trip2(db, published, 9)
    fake_stock.receipt(world.depot.id, world.products["GASOIL"].id, at(7), 8000)
    body = await _open_shortage(client, auth_headers, world, liters=9000)
    assert body["status"] == "no_impact" and body["impacted_trips"] == []
    # La projection est demandée à l'heure de chaque chargement, hors lignée examinée (RS-07).
    asked = [(when, exclude) for _, _, when, exclude in fake_stock.projections]
    assert {when for when, _ in asked} >= {at(5), at(9)}
    assert all(published.id in exclude for _, exclude in asked)


async def test_RS_08_reception_prevue_apres_le_chargement_ne_le_couvre_pas(
    client, db, auth_headers, world, published, spare, fake_stock
):
    await _delay_trip2(db, published, 9)
    fake_stock.receipt(world.depot.id, world.products["GASOIL"].id, at(11), 8000)
    body = await _open_shortage(client, auth_headers, world, liters=9000)
    assert [(t["trip_seq"], t["covered_l"], t["shortfall_l"]) for t in body["impacted_trips"]] == [
        (2, 1000, 8000)
    ]


async def test_RS_08_tournee_deja_chargee_ne_compte_plus(
    client, auth_headers, world, published, spare, fake_stock
):
    """Même calcul que RM-08 V2 : seules les tournées `planned` / `at_depot` prennent au déplaçable."""
    fleet = await auth_headers("fleet")
    trip1 = trip_by_seq(await get_plan(client, fleet, published.id), 1)
    await record_loading(client, fleet, trip1)
    await advance(client, fleet, trip1["id"], "at_depot", "loaded")
    body = await _open_shortage(client, auth_headers, world, liters=9000)
    assert body["status"] == "no_impact" and body["planned_unloaded_l"] == 9000 and body["loaded_l"] == 8000
