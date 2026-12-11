"""API du stock (`docs/CONTRATS.md` §9.2), compatibilité `/availability/depot-stocks`, reprise des saisies."""

import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text

from app.availability.models import DailyDepotStock
from app.core.enums import StockMovementKind, StockMovementStatus, TripStatus
from app.stock import service
from app.stock.models import StockMovement
from tests.integration.loading.factory import at, iso
from tests.integration.stock.conftest import count, load

DAY = "2027-01-12"


async def test_RS_01_post_counts_supply_et_ecart(client, auth_headers, scenario):
    headers = await auth_headers("supply")
    body = {
        "depot_id": str(scenario.depot.id),
        "product_id": str(scenario.products["SUPER"].id),
        "movable_l": 50_000,
        "occurred_at": iso(at(4)),
    }
    first = await client.post("/stock/counts", json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["variance_l"] is None
    second = await client.post(
        "/stock/counts", json={**body, "movable_l": 49_000, "occurred_at": iso(at(6))}, headers=headers
    )
    assert second.json()["variance_l"] == -1_000

    stocks = await client.get(
        "/stock/depots", params={"at": iso(at(7))}, headers=await auth_headers("manager")
    )
    assert stocks.status_code == 200
    [item] = stocks.json()["items"]
    assert item["depot_code"] == scenario.depot.code and item["product_code"] == "SUPER"
    assert (item["movable_l"], item["in_transit_l"], item["real_l"]) == (49_000, 0, 49_000)
    assert item["last_count_variance_l"] == -1_000 and item["last_count_at"] == "2027-01-12T06:00:00Z"


async def test_droits_par_role(client, auth_headers, scenario):
    body = {
        "depot_id": str(scenario.depot.id),
        "product_id": str(scenario.products["SUPER"].id),
        "movable_l": 1,
    }
    for role in ("dispatcher", "fleet", "manager"):
        response = await client.post("/stock/counts", json=body, headers=await auth_headers(role))
        assert response.status_code == 403, role
    receipt = {**body, "volume_l": 10, "expected_at": iso(at(9))}
    del receipt["movable_l"]
    assert (
        await client.post("/stock/receipts", json=receipt, headers=await auth_headers("fleet"))
    ).status_code == 403
    assert (
        await client.post("/stock/counts", json=body, headers=await auth_headers("admin"))
    ).status_code == 200
    for path in ("/stock/depots", "/stock/movements", "/stock/on-board"):
        for role in ("dispatcher", "fleet", "supply", "manager"):
            assert (await client.get(path, headers=await auth_headers(role))).status_code == 200, (path, role)
    assert (await client.get("/stock/depots")).status_code == 401


async def test_RS_03_receptions_prevue_puis_confirmee_par_api(client, auth_headers, scenario):
    headers = await auth_headers("supply")
    body = {
        "depot_id": str(scenario.depot.id),
        "product_id": str(scenario.products["SUPER"].id),
        "volume_l": 6_000,
        "expected_at": iso(at(10)),
    }
    created = await client.post("/stock/receipts", json=body, headers=headers)
    assert created.status_code == 201, created.text
    receipt = created.json()
    assert (receipt["kind"], receipt["status"], receipt["occurred_at"]) == (
        "receipt",
        "planned",
        "2027-01-12T10:00:00Z",
    )
    assert receipt["actor_name"] == "Test supply"

    confirmed = await client.post(
        f"/stock/receipts/{receipt['id']}/confirm",
        json={"volume_l": 5_950, "occurred_at": iso(at(10, 20))},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["status"], confirmed.json()["volume_l"]) == ("done", 5_950)
    again = await client.post(
        f"/stock/receipts/{receipt['id']}/confirm",
        json={"volume_l": 1, "occurred_at": iso(at(11))},
        headers=headers,
    )
    assert again.status_code == 409


async def test_RS_05_annulation_par_api(client, db, auth_headers, scenario):
    await count(db, scenario, "SUPER", 50_000, hour=4)
    loading_id = await load(db, scenario, 0, "SUPER", 10_000, hour=7)

    refused = await client.post(
        f"/stock/movements/{loading_id}/cancel", json={"reason": "x"}, headers=await auth_headers("fleet")
    )
    assert refused.status_code == 403
    response = await client.post(
        f"/stock/movements/{loading_id}/cancel",
        json={"reason": "Bon saisi sur le mauvais camion"},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["kind"], body["cancels_id"], body["reason"]) == (
        "adjustment",
        str(loading_id),
        "Bon saisi sur le mauvais camion",
    )
    again = await client.post(
        f"/stock/movements/{loading_id}/cancel", json={"reason": "bis"}, headers=await auth_headers("supply")
    )
    assert again.status_code == 409
    missing = await client.post(
        f"/stock/movements/{scenario.depot.id}/cancel",
        json={"reason": "bis"},
        headers=await auth_headers("supply"),
    )
    assert missing.status_code == 404


async def test_liste_des_mouvements_filtree_et_paginee(client, db, auth_headers, scenario):
    headers = await auth_headers("manager")
    await count(db, scenario, "SUPER", 50_000, hour=4)
    await count(db, scenario, "GASOIL", 20_000, hour=4)
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    await load(db, scenario, 2, "GASOIL", 5_000, hour=7)

    page = await client.get("/stock/movements", params={"limit": 3}, headers=headers)
    assert page.status_code == 200
    assert page.json()["total"] == 4 and len(page.json()["items"]) == 3
    loadings = await client.get(
        "/stock/movements", params={"kind": "loading", "truck_id": str(scenario.truck.id)}, headers=headers
    )
    items = loadings.json()["items"]
    assert {i["compartment_position"] for i in items} == {1, 3}
    assert {i["truck_plate"] for i in items} == {scenario.truck.plate}
    assert all(i["origin_depot_code"] == scenario.depot.code for i in items)
    window = await client.get(
        "/stock/movements",
        params={"from": iso(at(6)), "to": iso(at(8)), "product_id": str(scenario.products["SUPER"].id)},
        headers=headers,
    )
    assert [i["kind"] for i in window.json()["items"]] == ["loading"]


async def test_RS_10_produit_a_bord_par_api(client, db, auth_headers, scenario):
    headers = await auth_headers("dispatcher")
    await count(db, scenario, "SUPER", 50_000, hour=4)
    await load(db, scenario, 1, "SUPER", 4_000, hour=7)
    scenario.trip.status = TripStatus.COMPLETED
    await db.flush()

    response = await client.get(
        "/stock/on-board", params={"at": iso(at(12)), "unsettled": "true"}, headers=headers
    )
    assert response.status_code == 200
    [line] = response.json()["items"]
    assert (line["truck_plate"], line["compartment_position"], line["product_code"]) == (
        scenario.truck.plate,
        2,
        "SUPER",
    )
    assert (line["origin_depot_code"], line["volume_l"], line["unsettled"]) == (
        scenario.depot.code,
        4_000,
        True,
    )
    assert line["trip_id"] == str(scenario.trip.id) and line["since"] == "2027-01-12T07:00:00Z"
    settled = await client.get(
        "/stock/on-board", params={"at": iso(at(12)), "unsettled": "false"}, headers=headers
    )
    assert settled.json()["items"] == []


# ── Compatibilité /availability/depot-stocks ─────────────────────────────────


async def test_RS_08_saisie_inferieure_au_charge_jamais_refusee(client, db, auth_headers, scenario):
    headers = await auth_headers("supply")
    pair = {"depot_id": str(scenario.depot.id), "product_id": str(scenario.products["SUPER"].id)}
    response = await client.put(
        "/availability/depot-stocks",
        params={"day": DAY},
        json={"items": [{**pair, "available_l": 30_000, "occurred_at": iso(at(4))}]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    await load(db, scenario, 0, "SUPER", 10_000, hour=7)
    await load(db, scenario, 1, "SUPER", 10_000, hour=7)

    # 5 000 L restants au dépôt : moins que ce qui a été chargé (20 000 L), jamais refusé.
    response = await client.put(
        "/availability/depot-stocks",
        params={"day": DAY},
        json={"items": [{**pair, "available_l": 5_000, "occurred_at": iso(at(8))}]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    [row] = response.json()
    assert row["available_l"] == 5_000
    assert (row["movable_l"], row["in_transit_l"], row["real_l"]) == (5_000, 20_000, 25_000)
    assert row["last_count_variance_l"] == -5_000  # 5 000 − (30 000 − 20 000)

    counts = (
        (await db.execute(select(StockMovement).where(StockMovement.kind == StockMovementKind.COUNT)))
        .scalars()
        .all()
    )
    assert sorted(c.occurred_at for c in counts) == [at(4), at(8)]
    listing = await client.get("/availability/depot-stocks", params={"day": DAY}, headers=headers)
    row = next(r for r in listing.json()["items"] if r["product_code"] == "SUPER")
    assert (row["movable_l"], row["in_transit_l"], row["planned_receipts_l"]) == (5_000, 20_000, 0)
    gasoil = next(r for r in listing.json()["items"] if r["product_code"] == "GASOIL")
    assert gasoil["movable_l"] is None and gasoil["real_l"] is None


async def test_effacement_d_une_saisie_sans_mouvement(client, db, auth_headers, scenario):
    headers = await auth_headers("supply")
    pair = {"depot_id": str(scenario.depot.id), "product_id": str(scenario.products["SUPER"].id)}
    for value in (30_000, None):
        response = await client.put(
            "/availability/depot-stocks",
            params={"day": DAY},
            json={"items": [{**pair, "available_l": value}]},
            headers=headers,
        )
        assert response.status_code == 200, response.text
    movements = (await db.execute(select(StockMovement))).scalars().all()
    assert [m.kind for m in movements] == [StockMovementKind.COUNT]


# ── Reprise des saisies existantes (migration v1_stock_mouvements) ──────────


def _migration():
    path = Path(__file__).parents[3] / "alembic" / "versions" / "v1_stock_mouvements.py"
    spec = importlib.util.spec_from_file_location("v1_stock_mouvements", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_RS_01_reprise_des_saisies_en_inventaires_idempotente(db, scenario):
    super_id = scenario.products["SUPER"].id
    for hour, value in ((5, Decimal(40_000)), (6, None), (7, Decimal(38_000))):
        db.add(
            DailyDepotStock(
                depot_id=scenario.depot.id,
                product_id=super_id,
                day=date(2027, 1, 12),
                available_l=value,
                entered_at=at(hour),
            )
        )
    await db.flush()
    sql = text(_migration().BACKFILL_SQL)
    await db.execute(sql)
    await db.execute(sql)  # idempotente

    rows = (await db.execute(select(StockMovement).order_by(StockMovement.occurred_at))).scalars().all()
    assert [(r.kind, r.status, r.occurred_at, r.volume_l, r.variance_l) for r in rows] == [
        (StockMovementKind.COUNT, StockMovementStatus.DONE, at(5), Decimal(40_000), None),
        (StockMovementKind.COUNT, StockMovementStatus.DONE, at(7), Decimal(38_000), None),
    ]
    view = await service.depot_stock(db, scenario.depot.id, super_id, at(8))
    assert view.movable_l == Decimal(38_000)
