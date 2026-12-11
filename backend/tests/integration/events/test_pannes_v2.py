"""Addendum V2 §5 — pannes : quatre options (RP-01 à RP-04), lieu (RP-05), remise en service (RP-06),
issue du produit à bord (RS-11) et alerte « produit à bord non soldé » (RS-12). Lot V4.

Les lots V1 (stock), V3 (horaires hors dépôt) et V5 (indisponibilités datées) sont simulés
(`v2_fakes.py`), selon `docs/CONTRATS.md` §9.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.availability.models import DailyResourceStatus
from app.core.enums import OnBoardOutcome, OrderStatus
from app.core.geo import latlon
from app.events.models import Event
from app.orders.models import Order
from app.planning import service as planning_service
from app.planning.checking import load_plan
from app.planning.models import Plan, Trip
from tests.integration.events.conftest import DAY, at, iso
from tests.integration.events.helpers import deliver, get_plan, start_trip, trip_by_seq

LOCATION = {"lat": 4.07, "lon": 9.735}  # entre ST-01 et ST-02


async def _broken_trip1(client, headers, published, world, stock, *, deliver_first=True) -> dict:
    """Tournée 1 chargée et partie, ST-01 livrée ; le stock simulé porte ce qui reste à bord :
    6 000 L de SUPER (compartiment 1) et 8 000 L de GASOIL (compartiment 2)."""
    trip1 = trip_by_seq(await get_plan(client, headers, published.id), 1)
    await start_trip(client, headers, trip1)
    delivered: dict[str, float] = {}
    if deliver_first:
        await deliver(client, headers, trip1["stops"][0])
        for d in trip1["stops"][0]["deliveries"]:
            delivered[d["product_id"]] = delivered.get(d["product_id"], 0) + d["planned_l"]
    for load in trip1["loads"]:
        volume = load["planned_l"] - delivered.pop(load["product_id"], 0)
        if volume > 0:
            stock.put(
                world.trucks["LT-001-AA"].id,
                uuid.UUID(load["compartment_id"]),
                uuid.UUID(load["product_id"]),
                volume,
                trip_id=uuid.UUID(trip1["id"]),
            )
    return trip1


def _compartment(truck, position: int) -> uuid.UUID:
    return next(c.id for c in truck.compartments if c.position == position)


async def _count(db, model, *where) -> int:
    return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


# --------------------------------------------------------------------------- RP-01


async def test_RP_01_rechargement_le_produit_reste_en_transit_et_le_camion_reste_indisponible(
    client, db, auth_headers, world, published, spare, stock_v1, periods_v5
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "replacement_truck_id": str(spare.truck.id),
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["option"] == "reload_at_depot" and body["published"] is True
    # RS-12 : le produit reste en transit sur le camion en panne, aucun mouvement de stock.
    assert sorted(i["volume_l"] for i in body["on_board"]) == [6000, 8000]
    assert all(i["truck_plate"] == "LT-001-AA" and "RS-12" in i["fate"] for i in body["on_board"])
    assert stock_v1.settled == [] and body["movement_ids"] == []
    payload = body["event"]["payload"]
    assert payload["rule_code"] == "RP-01" and payload["on_board_l"] == 14000
    assert "Reste à bord du camion en panne" in body["event"]["summary"]
    assert body["location"]["source"] == "estimated"
    # RP-06 : indisponibilité ouverte sans fin, rattachée à l'événement.
    ((resource, truck_id, start, reason, event_id),) = periods_v5.opened
    assert resource == "truck" and truck_id == world.trucks["LT-001-AA"].id
    assert start == at(8, 0) and "Panne déclarée à 09:00" in reason
    assert str(event_id) == body["event"]["id"] and payload["period_opened"] is True


async def test_RP_01_sans_option_ni_produit_a_bord_rechargement_au_depot(
    client, auth_headers, world, published, spare
):
    """Sans option ni produit à bord : rechargement au dépôt (RP-01) ; le camion en panne devient
    indisponible jusqu'à sa remise en service (RP-06, période ouverte)."""
    headers = await auth_headers("dispatcher")
    trip1 = next(t for t in published.trips if t.seq == 1)
    body = (
        await client.post(
            "/events/truck-breakdown",
            json={"trip_id": str(trip1.id), "replacement_truck_id": str(spare.truck.id)},
            headers=headers,
        )
    ).json()
    assert body["option"] == "reload_at_depot" and body["on_board"] == []
    assert body["event"]["payload"]["period_opened"] is True


async def test_RP_01_camion_de_remplacement_obligatoire(client, auth_headers, world, published):
    trip1 = next(t for t in published.trips if t.seq == 1)
    response = await client.post(
        "/events/truck-breakdown",
        json={"trip_id": str(trip1.id), "option": "reload_at_depot"},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 422 and response.json()["details"][0]["field"] == "replacement_truck_id"


# --------------------------------------------------------------------------- RP-02


async def test_RP_02_transbordement_sur_place_sans_passage_au_depot(
    client, db, auth_headers, world, published, spare, stock_v1, periods_v5, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "transfer_on_site",
            "transfer_truck_id": str(spare.truck.id),
            "location": LOCATION,
            "occurred_at": iso(at(8, 0)),
            "reason": "Boîte de vitesses",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["option"] == "transfer_on_site" and body["published"] is True, body["violations"]
    assert body["location"] == {**LOCATION, "source": "gps", "label": "coordonnées GPS saisies"}

    # Mouvements `transfer` : compartiment 1 (SUPER) → 2 (12 000 L), compartiment 2 (GASOIL) → 2 ? non :
    # chaque compartiment va dans le plus petit compartiment compatible libre.
    (settle,) = stock_v1.settled
    assert settle["outcome"] == OnBoardOutcome.TRANSFER and settle["truck_id"] == world.trucks["LT-001-AA"].id
    assert settle["to_truck_id"] == spare.truck.id and str(settle["event_id"]) == body["event"]["id"]
    broken = world.trucks["LT-001-AA"]
    assert settle["to_compartments"] == {
        _compartment(broken, 2): _compartment(spare.truck, 2),  # 8 000 L de GASOIL → 12 000 L
        _compartment(broken, 1): _compartment(spare.truck, 1),  # 6 000 L de SUPER → 18 000 L
    }
    assert len(body["movement_ids"]) == 2
    assert {line.truck_id for line in stock_v1.lines} == {spare.truck.id}

    # La tournée de remplacement part du lieu de la panne, sans chargement au dépôt.
    new = trip_by_seq(body["plan"], 3)
    assert new["id"] == body["new_trip_id"] and new["truck_plate"] == "LT-003-CC"
    assert [s["station_code"] for s in new["stops"]] == ["ST-02", "ST-03"]
    # Ses lignes de chargement décrivent le produit transbordé (à bord au départ), pas un chargement.
    assert sorted((x["compartment_position"], x["planned_l"]) for x in new["loads"]) == [(1, 6000), (2, 8000)]
    row = await db.get(Trip, uuid.UUID(new["id"]))
    await db.refresh(row)
    assert (latlon(row.start_location), row.loads_at_depot) == ((LOCATION["lat"], LOCATION["lon"]), False)
    # Le camion de remplacement rejoint le lieu depuis le dépôt (quelques minutes de route).
    assert iso(at(8, 0)) < new["planned_start_at"] < iso(at(8, 30))
    assert new["planned_start_at"] < new["stops"][0]["planned_arrival_at"]
    origin = trip_by_seq(body["plan"], 1)
    assert origin["status"] == "completed" and [s["station_code"] for s in origin["stops"]] == ["ST-01"]

    payload = body["event"]["payload"]
    assert payload["rule_code"] == "RP-02" and payload["transferred_l"] == 14000
    assert payload["left_on_board_l"] == 0 and payload["movement_ids"] == body["movement_ids"]
    summary = body["event"]["summary"]
    assert (
        "transbordement sur place vers le camion LT-003-CC" in summary and "sans passer au dépôt" in summary
    )
    # RP-06 pour le camion en panne.
    assert [o[1] for o in periods_v5.opened] == [broken.id]

    # Recontrôle et nouvelle version : le départ hors dépôt survit (copie de version, recalcul).
    draft, _ = await planning_service.new_version_with_ids(db, uuid.UUID(body["plan_id"]), reason="Test")
    await planning_service.recheck_plan(db, draft.id)
    copy = next(t for t in (await load_plan(db, draft.id)).trips if t.seq == 3)
    assert (latlon(copy.start_location), copy.loads_at_depot) == ((LOCATION["lat"], LOCATION["lon"]), False)
    assert [s.seq for s in copy.stops] == [1, 2]
    assert sorted(float(x.planned_l) for x in copy.compartment_loads) == [6000, 8000]


async def test_RP_02_tournee_de_transbordement_sans_bon_de_chargement(
    client, auth_headers, world, published, spare, stock_v1, periods_v5
):
    """La tournée de transbordement ne passe pas au dépôt : un bon de chargement est refusé (il ferait
    sortir du dépôt un produit déjà à bord) ; elle passe « chargée » puis « en cours » sans bon."""
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    body = (
        await client.post(
            "/events/truck-breakdown",
            json={
                "trip_id": trip1["id"],
                "option": "transfer_on_site",
                "transfer_truck_id": str(spare.truck.id),
                "location": LOCATION,
                "occurred_at": iso(at(8, 0)),
            },
            headers=headers,
        )
    ).json()
    new = trip_by_seq(body["plan"], 3)
    assert new["loads_at_depot"] is False and new["transfer_at_start"] is True
    assert (new["start_lat"], new["start_lon"]) == (LOCATION["lat"], LOCATION["lon"])

    fleet = await auth_headers("fleet")
    loading = {
        "arrived_at": iso(at(8, 10)),
        "started_at": iso(at(8, 15)),
        "finished_at": iso(at(8, 40)),
        "lines": [
            {
                "compartment_id": x["compartment_id"],
                "product_id": x["product_id"],
                "observed_l": x["planned_l"],
                "observed_temp_c": 28,
            }
            for x in new["loads"]
        ],
    }
    refused = await client.post(f"/trips/{new['id']}/loading", json=loading, headers=fleet)
    assert refused.status_code == 409 and refused.json()["code"] == "no_depot_loading"
    for status in ("at_depot", "loaded", "in_progress"):
        response = await client.put(f"/trips/{new['id']}/status", json={"status": status}, headers=fleet)
        assert response.status_code == 200, response.text
    assert response.json()["loads_at_depot"] is False and response.json()["loading_recorded"] is False


async def test_RP_02_compartiments_incompatibles_refus_explicite(
    client, db, auth_headers, world, published, spare, stock_v1, timing_v3, rules_v2
):
    """Camion à compartiment réservé au super (RM-07) : le gasoil ne peut pas être transbordé, les arrêts
    ne seraient pas couverts → refus, aucune version ni mouvement ; le rechargement (RP-01) reste possible."""
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "transfer_on_site",
            "transfer_truck_id": str(spare.super_only.id),
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "rule_violation" and "RP-01" in error["message"]
    codes = {d["rule_code"] for d in error["details"]}
    assert "RM-07" in codes and "RP-02" in codes
    assert stock_v1.settled == []
    assert await _count(db, Plan) == 1


async def test_RP_02_correspondance_explicite_controlee_RM_05(
    client, auth_headers, world, published, spare, stock_v1, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    broken = world.trucks["LT-001-AA"]
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "transfer_on_site",
            "transfer_truck_id": str(spare.small.id),
            "compartment_map": {str(_compartment(broken, 1)): str(_compartment(spare.small, 1))},
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 409
    assert [d["rule_code"] for d in response.json()["details"]][0] == "RM-05"


async def test_RP_02_sans_produit_a_bord_connu(client, auth_headers, world, published, spare, stock_v1):
    trip1 = next(t for t in published.trips if t.seq == 1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": str(trip1.id),
            "option": "transfer_on_site",
            "transfer_truck_id": str(spare.truck.id),
        },
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 409 and response.json()["code"] == "nothing_on_board"


async def test_RP_02_le_camion_en_tournee_rejoint_le_lieu_apres_sa_tournee_en_cours(
    client, auth_headers, world, published, spare, stock_v1, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    trip2 = trip_by_seq(await get_plan(client, headers, published.id), 2)
    during = datetime.fromisoformat(trip2["planned_depart_at"].replace("Z", "+00:00")) + timedelta(minutes=10)
    response = await client.get(
        "/events/breakdown-options",
        params={"trip_id": trip1["id"], "occurred_at": iso(during), **LOCATION},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    rp02 = next(o for o in response.json()["options"] if o["option"] == "transfer_on_site")
    busy = next(c for c in rp02["replacement_truck_candidates"] if c["plate"] == "LT-002-BB")
    assert busy["busy_until"] == trip2["planned_return_at"]
    assert busy["arrival_at"] > trip2["planned_return_at"]
    free = next(c for c in rp02["replacement_truck_candidates"] if c["plate"] == "LT-003-CC")
    assert free["busy_until"] is None and free["arrival_at"] < busy["arrival_at"]


# --------------------------------------------------------------------------- RP-03


async def test_RP_03_depannage_la_meme_tournee_reprend_depuis_le_lieu(
    client, db, auth_headers, world, published, spare, stock_v1, periods_v5, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "repair_on_site",
            "repair_delay_min": 90,
            "location": LOCATION,
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["option"] == "repair_on_site" and body["new_trip_id"] is None
    plan = body["plan"]
    assert sorted(t["seq"] for t in plan["trips"]) == [1, 2]  # aucune tournée de remplacement
    trip = trip_by_seq(plan, 1)
    assert trip["id"] == body["trip_id"] == body["origin_trip_id"] and trip["truck_plate"] == "LT-001-AA"
    assert [(s["seq"], s["station_code"], s["status"]) for s in trip["stops"]] == [
        (1, "ST-01", "delivered"),
        (2, "ST-02", "pending"),
        (3, "ST-03", "pending"),
    ]
    # Reprise après le délai de dépannage, depuis le lieu de la panne, sans repasser au dépôt.
    assert trip["planned_start_at"] == iso(at(9, 30)) and trip["status"] == "in_progress"
    assert trip["stops"][1]["planned_arrival_at"] > iso(at(9, 30))
    assert trip["stops"][0]["actual_arrival_at"] == iso(at(7, 25))  # réalisé conservé
    row = await db.get(Trip, uuid.UUID(trip["id"]))
    assert (latlon(row.start_location)[0], row.loads_at_depot) == (LOCATION["lat"], False)
    # Le produit reste à bord ; le camion n'est pas rendu indisponible.
    assert stock_v1.settled == [] and periods_v5.opened == []
    assert all(i["fate"] == "reste à bord et sera livré" for i in body["on_board"])
    assert (
        await _count(db, DailyResourceStatus, DailyResourceStatus.truck_id == world.trucks["LT-001-AA"].id)
        == 0
    )
    # Violations recontrôlées, publication selon L10-2.
    assert body["plan_version"] == 2
    assert body["published"] == (body["blocking_count"] == 0)
    assert "dépannage sur place estimé à 90 min" in body["event"]["summary"]
    assert body["event"]["payload"]["resume_at"].startswith(at(9, 30).isoformat()[:16])


async def test_RP_03_horaires_tardifs_recontroles_version_en_brouillon(
    client, auth_headers, world, published, stock_v1, timing_v3, rules_v2
):
    """Un dépannage très long pousse les arrêts hors des horaires des stations (RM-10) ou au-delà de la
    durée de service (RM-11) : la version reste en brouillon avec ses violations (L10-2)."""
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    body = (
        await client.post(
            "/events/truck-breakdown",
            json={
                "trip_id": trip1["id"],
                "option": "repair_on_site",
                "repair_delay_min": 600,
                "occurred_at": iso(at(8, 0)),
            },
            headers=headers,
        )
    ).json()
    assert body["published"] is False and body["blocking_count"] > 0
    assert {"RM-10", "RM-11"} & {v["rule_code"] for v in body["violations"]}


async def test_RP_03_delai_de_depannage_obligatoire(client, auth_headers, world, published):
    trip1 = next(t for t in published.trips if t.seq == 1)
    response = await client.post(
        "/events/truck-breakdown",
        json={"trip_id": str(trip1.id), "option": "repair_on_site"},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 422 and response.json()["details"][0]["field"] == "repair_delay_min"


# --------------------------------------------------------------------------- RP-04


async def test_RP_04_perte_mouvements_loss_et_arrets_non_livres_a_replanifier(
    client, db, auth_headers, world, published, stock_v1, periods_v5
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    response = await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "loss",
            "loss_reason": "Citerne percée, produit répandu",
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    (settle,) = stock_v1.settled
    assert settle["outcome"] == OnBoardOutcome.LOSS and settle["reason"] == "Citerne percée, produit répandu"
    assert settle["compartment_ids"] is None and str(settle["event_id"]) == body["event"]["id"]
    assert len(body["movement_ids"]) == 2 and stock_v1.lines == []
    # Les arrêts non livrés sortent du plan ; leurs commandes repassent `confirmed` (reliquat).
    trip = trip_by_seq(body["plan"], 1)
    assert trip["status"] == "completed" and [s["station_code"] for s in trip["stops"]] == ["ST-01"]
    assert sorted(t["seq"] for t in body["plan"]["trips"]) == [1, 2]
    statuses = {
        k: (await db.execute(select(Order.status).where(Order.id == world.orders[k].id))).scalar_one()
        for k in ("o1", "o2", "o3")
    }
    assert statuses == {"o1": OrderStatus.DELIVERED, "o2": OrderStatus.CONFIRMED, "o3": OrderStatus.CONFIRMED}
    assert set(body["released_order_ids"]) == {str(world.orders["o2"].id), str(world.orders["o3"].id)}
    unserved = {u["order_id"] for u in body["plan"]["unserved"]}
    assert {str(world.orders["o2"].id), str(world.orders["o3"].id)} <= unserved
    # o3 est urgente : non servie, elle bloque la publication (RM-15) — le dispatcher la replanifie.
    assert body["published"] is False and "RM-15" in {v["rule_code"] for v in body["violations"]}
    assert (
        "déclaré perdu" in body["event"]["summary"]
        and "2 commande(s) à replanifier" in body["event"]["summary"]
    )
    assert [o[1] for o in periods_v5.opened] == [world.trucks["LT-001-AA"].id]


async def test_RP_04_motif_obligatoire(client, auth_headers, world, published):
    trip1 = next(t for t in published.trips if t.seq == 1)
    response = await client.post(
        "/events/truck-breakdown",
        json={"trip_id": str(trip1.id), "option": "loss", "loss_reason": "  "},
        headers=await auth_headers("dispatcher"),
    )
    assert response.status_code == 422 and response.json()["details"][0]["field"] == "loss_reason"


# --------------------------------------------------------------------------- RP-05 et assistant


async def test_RP_05_lieu_estime_entre_le_dernier_arret_fait_et_le_suivant(
    client, auth_headers, world, published, stock_v1
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    body = (
        await client.get(
            "/events/breakdown-options",
            params={"trip_id": trip1["id"], "occurred_at": iso(at(8, 0))},
            headers=headers,
        )
    ).json()
    location = body["location"]
    assert location["source"] == "estimated" and "ST-01" in location["label"] and "ST-02" in location["label"]
    assert 4.06 <= location["lat"] <= 4.08 and 9.72 <= location["lon"] <= 9.75
    # Avant le départ : le dépôt.
    trip2 = trip_by_seq(await get_plan(client, headers, published.id), 2)
    early = (
        await client.get("/events/breakdown-options", params={"trip_id": trip2["id"]}, headers=headers)
    ).json()
    assert early["location"]["source"] == "depot" and "SCDP-DLA" in early["location"]["label"]


async def test_assistant_de_panne_quatre_options_sans_ecriture(
    client, db, auth_headers, world, published, spare, stock_v1, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    plans, events = await _count(db, Plan), await _count(db, Event)
    response = await client.get(
        "/events/breakdown-options",
        params={"trip_id": trip1["id"], "occurred_at": iso(at(8, 0)), "repair_delay_min": 60, **LOCATION},
        headers=await auth_headers("manager"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (await _count(db, Plan), await _count(db, Event)) == (plans, events)
    assert stock_v1.settled == []
    assert body["trip"]["seq"] == 1 and body["location"]["source"] == "gps"
    assert sorted(i["volume_l"] for i in body["on_board"]) == [6000, 8000]
    options = {o["option"]: o for o in body["options"]}
    assert [o["rule_code"] for o in body["options"]] == ["RP-01", "RP-02", "RP-03", "RP-04"]
    assert all(o["available"] for o in options.values()), [o["reason_unavailable"] for o in options.values()]
    assert all(o["summary"] for o in options.values())
    for option in options.values():
        assert [s["station_code"] for s in option["affected_stops"]] == ["ST-02", "ST-03"]

    rp01 = options["reload_at_depot"]
    assert rp01["replacement_truck_candidates"][0]["eligible"] is True
    assert "recharge au dépôt" in rp01["summary"]
    rp02 = options["transfer_on_site"]
    by_plate = {c["plate"]: c for c in rp02["replacement_truck_candidates"]}
    assert by_plate["LT-003-CC"]["eligible"] is True and by_plate["LT-003-CC"]["transferable_l"] == 14000
    assert by_plate["LT-003-CC"]["compartment_map"]
    assert by_plate["LT-005-EE"]["eligible"] is False  # compartiment réservé au super (RM-07)
    assert by_plate["LT-004-DD"]["eligible"] is False  # trop petit (RM-05)
    assert all(i["to_truck_id"] == str(spare.truck.id) for i in rp02["on_board"])
    assert all(s["simulated_arrival_at"] for s in rp02["affected_stops"])
    assert "LT-003-CC" in rp02["summary"] and "sans passer au dépôt" in rp02["summary"]
    rp03 = options["repair_on_site"]
    assert "en 60 min" in rp03["summary"] and rp03["affected_stops"][0]["simulated_arrival_at"] > iso(
        at(9, 0)
    )
    rp04 = options["loss"]
    assert "14 000 L" in rp04["summary"] and "2 commande(s)" in rp04["summary"]
    assert "RM-15" in {v["rule_code"] for v in rp04["violations"]}  # o3 urgente non servie


async def test_assistant_de_panne_sans_produit_a_bord_rp02_indisponible(
    client, auth_headers, world, published
):
    trip1 = next(t for t in published.trips if t.seq == 1)
    body = (
        await client.get(
            "/events/breakdown-options",
            params={"trip_id": str(trip1.id)},
            headers=await auth_headers("dispatcher"),
        )
    ).json()
    rp02 = next(o for o in body["options"] if o["option"] == "transfer_on_site")
    assert rp02["available"] is False and "rien à transborder" in rp02["reason_unavailable"]


# --------------------------------------------------------------------------- RP-06


async def test_RP_06_indisponible_jusqu_a_la_remise_en_service(
    client, db, auth_headers, world, published, spare, stock_v1, periods_v5
):
    headers = await auth_headers("dispatcher")
    broken = world.trucks["LT-001-AA"]
    trip1 = next(t for t in published.trips if t.seq == 1)
    breakdown = (
        await client.post(
            "/events/truck-breakdown",
            json={
                "trip_id": str(trip1.id),
                "replacement_truck_id": str(spare.truck.id),
                "occurred_at": iso(at(8, 0)),
            },
            headers=headers,
        )
    ).json()
    assert len(periods_v5.opened) == 1 and periods_v5.opened[0][2] == at(8, 0)
    # Avant la remise en service : refus d'une heure antérieure à la panne.
    early = await client.post(
        f"/trucks/{broken.id}/repaired", json={"occurred_at": iso(at(7, 0))}, headers=headers
    )
    assert early.status_code == 422

    response = await client.post(
        f"/trucks/{broken.id}/repaired",
        json={"occurred_at": iso(at(13, 0)), "comment": "Pompe changée"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period_closed"] is True and periods_v5.closed == [("truck", broken.id, at(13, 0))]
    assert body["broken_since"] == iso(at(8, 0)) and body["truck_plate"] == "LT-001-AA"
    event = body["event"]
    assert event["type"] == "truck_repaired" and event["type_label"] == "Remise en service d'un camion"
    assert "LT-001-AA remis en service" in event["summary"] and event["truck_plate"] == "LT-001-AA"
    assert event["payload"]["breakdown_event_id"] == breakdown["event"]["id"]
    # La marque du jour posée par la panne est levée.
    mark = (
        await db.execute(
            select(DailyResourceStatus).where(
                DailyResourceStatus.day == DAY, DailyResourceStatus.truck_id == broken.id
            )
        )
    ).scalar_one()
    assert mark.available is True and mark.reason == "Remis en service à 14:00"
    # Plus de panne en cours : seconde remise en service refusée.
    again = await client.post(f"/trucks/{broken.id}/repaired", json={}, headers=headers)
    assert again.status_code == 409 and again.json()["code"] == "truck_not_broken"
    # Journal du jour.
    journal = (
        await client.get(
            "/events", params={"day": DAY.isoformat(), "type": "truck_repaired"}, headers=headers
        )
    ).json()
    assert [e["id"] for e in journal["items"]] == [event["id"]]


async def test_RP_06_un_depannage_sur_place_ne_rend_pas_indisponible(
    client, auth_headers, world, published, stock_v1, periods_v5, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "repair_on_site",
            "repair_delay_min": 30,
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    response = await client.post(f"/trucks/{world.trucks['LT-001-AA'].id}/repaired", json={}, headers=headers)
    assert response.status_code == 409 and periods_v5.opened == []


# --------------------------------------------------------------------------- RS-11


async def test_RS_11_issue_retour_en_cuve(client, auth_headers, world, published, stock_v1):
    headers = await auth_headers("dispatcher")
    truck = world.trucks["LT-001-AA"]
    product = world.products["SUPER"].id
    stock_v1.put(truck.id, _compartment(truck, 1), product, 3000, unsettled=True)
    stock_v1.put(truck.id, _compartment(truck, 2), world.products["GASOIL"].id, 2000, unsettled=True)
    missing = await client.post(
        f"/trucks/{truck.id}/on-board/settle", json={"outcome": "return"}, headers=headers
    )
    assert missing.status_code == 422 and missing.json()["details"][0]["field"] == "depot_id"
    response = await client.post(
        f"/trucks/{truck.id}/on-board/settle",
        json={
            "outcome": "return",
            "depot_id": str(world.depot.id),
            "compartment_ids": [str(_compartment(truck, 1))],
            "occurred_at": iso(at(15, 0)),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    (settle,) = stock_v1.settled
    assert settle["outcome"] == OnBoardOutcome.RETURN and settle["depot_id"] == world.depot.id
    assert (
        settle["compartment_ids"] == [_compartment(truck, 1)]
        and str(settle["event_id"]) == body["event"]["id"]
    )
    assert len(body["movement_ids"]) == 1 and [i["volume_l"] for i in body["settled"]] == [3000]
    event = body["event"]
    assert event["type"] == "on_board_outcome" and event["type_label"] == "Issue du produit à bord"
    assert event["summary"] == (
        "Produit à bord du camion LT-001-AA : 3 000 L de SUPER (compartiment 1) — "
        "retour en cuve au dépôt SCDP-DLA."
    )
    assert event["payload"]["movement_ids"] == body["movement_ids"] and event["day"] == DAY.isoformat()
    # Le compartiment 2 reste à bord, non soldé.
    assert [line.volume_l for line in stock_v1.lines] == [2000]


async def test_RS_11_issue_perte_motif_obligatoire(client, auth_headers, world, published, stock_v1):
    headers = await auth_headers("dispatcher")
    truck = world.trucks["LT-001-AA"]
    stock_v1.put(truck.id, _compartment(truck, 1), world.products["SUPER"].id, 3000, unsettled=True)
    refused = await client.post(
        f"/trucks/{truck.id}/on-board/settle", json={"outcome": "loss"}, headers=headers
    )
    assert refused.status_code == 422 and refused.json()["details"][0]["field"] == "reason"
    body = (
        await client.post(
            f"/trucks/{truck.id}/on-board/settle",
            json={"outcome": "loss", "reason": "Fuite"},
            headers=headers,
        )
    ).json()
    assert stock_v1.settled[0]["reason"] == "Fuite" and "déclaré perdu (Fuite)" in body["event"]["summary"]


async def test_RS_11_issue_transbordement_compatible_RM_05_06_07(
    client, auth_headers, world, published, spare, stock_v1
):
    headers = await auth_headers("dispatcher")
    truck = world.trucks["LT-001-AA"]
    gasoil = world.products["GASOIL"].id
    stock_v1.put(truck.id, _compartment(truck, 2), gasoil, 8000, unsettled=True)
    # RM-07 : le camion réservé au super refuse le gasoil.
    refused = await client.post(
        f"/trucks/{truck.id}/on-board/settle",
        json={"outcome": "transfer", "to_truck_id": str(spare.super_only.id)},
        headers=headers,
    )
    assert refused.status_code == 409 and refused.json()["details"][0]["rule_code"] == "RM-07"
    # RM-06 : un compartiment qui porte déjà un autre produit est écarté.
    stock_v1.put(spare.truck.id, _compartment(spare.truck, 2), world.products["SUPER"].id, 1000)
    response = await client.post(
        f"/trucks/{truck.id}/on-board/settle",
        json={"outcome": "transfer", "to_truck_id": str(spare.truck.id)},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert stock_v1.settled[-1]["to_compartments"] == {_compartment(truck, 2): _compartment(spare.truck, 1)}
    assert "transbordé sur le camion LT-003-CC" in response.json()["event"]["summary"]


async def test_RS_11_garder_a_bord_et_rien_a_solder(client, auth_headers, world, published, stock_v1):
    headers = await auth_headers("dispatcher")
    truck = world.trucks["LT-001-AA"]
    nothing = await client.post(
        f"/trucks/{truck.id}/on-board/settle", json={"outcome": "keep"}, headers=headers
    )
    assert nothing.status_code == 409 and nothing.json()["code"] == "nothing_on_board"
    stock_v1.put(truck.id, _compartment(truck, 1), world.products["SUPER"].id, 3000, unsettled=True)
    body = (
        await client.post(f"/trucks/{truck.id}/on-board/settle", json={"outcome": "keep"}, headers=headers)
    ).json()
    assert body["movement_ids"] == [] and "gardé à bord" in body["event"]["summary"]
    # Rôle : seul le dispatcher (ou l'admin) choisit l'issue.
    forbidden = await client.post(
        f"/trucks/{truck.id}/on-board/settle", json={"outcome": "keep"}, headers=await auth_headers("supply")
    )
    assert forbidden.status_code == 403


# --------------------------------------------------------------------------- RS-12


async def test_RS_12_alerte_produit_a_bord_non_solde_jusqu_a_son_issue(
    client, db, auth_headers, world, published, stock_v1
):
    """Cas couverts par le lot V1 (`unsettled`) : panne, livraison partielle sous le seuil, arrêt sauté.
    L'alerte est levée jusqu'à l'issue choisie, y compris les jours suivants."""
    headers = await auth_headers("dispatcher")
    truck = world.trucks["LT-001-AA"]
    trip1 = next(t for t in published.trips if t.seq == 1)
    stock_v1.put(
        truck.id, _compartment(truck, 1), world.products["SUPER"].id, 6000, trip_id=trip1.id, unsettled=True
    )
    stock_v1.put(spare_id := uuid.uuid4(), uuid.uuid4(), world.products["SUPER"].id, 1000, unsettled=False)
    assert spare_id  # produit en transit normal (tournée en cours) : pas d'alerte

    for day in (DAY, DAY + timedelta(days=1)):
        dashboard = (await client.get("/dashboard", params={"day": day.isoformat()}, headers=headers)).json()
        alerts = [a for a in dashboard["alerts"] if a["code"] == "on_board_unsettled"]
        assert len(alerts) == 1, day
        alert = alerts[0]
        assert alert["source"] == "stock" and alert["severity"] == "warning"
        assert alert["trip_id"] == str(trip1.id) and alert["payload"]["volume_l"] == 6000
        assert alert["message"].startswith("Produit à bord non soldé : camion LT-001-AA, 6 000 L de SUPER")

    await client.post(f"/trucks/{truck.id}/on-board/settle", json={"outcome": "keep"}, headers=headers)
    dashboard = (await client.get("/dashboard", params={"day": DAY.isoformat()}, headers=headers)).json()
    assert not [a for a in dashboard["alerts"] if a["code"] == "on_board_unsettled"]


async def test_RS_12_sans_lot_V1_pas_d_alerte(client, auth_headers, world, published):
    dashboard = (
        await client.get("/dashboard", params={"day": DAY.isoformat()}, headers=await auth_headers("manager"))
    ).json()
    assert not [a for a in dashboard["alerts"] if a["code"] == "on_board_unsettled"]


async def test_journal_resume_lisible_des_evenements_de_panne(
    client, auth_headers, world, published, spare, stock_v1, timing_v3, rules_v2
):
    headers = await auth_headers("dispatcher")
    trip1 = await _broken_trip1(client, headers, published, world, stock_v1)
    await client.post(
        "/events/truck-breakdown",
        json={
            "trip_id": trip1["id"],
            "option": "transfer_on_site",
            "transfer_truck_id": str(spare.truck.id),
            "occurred_at": iso(at(8, 0)),
        },
        headers=headers,
    )
    journal = (
        await client.get(
            "/events", params={"day": DAY.isoformat(), "type": "truck_breakdown"}, headers=headers
        )
    ).json()
    (event,) = journal["items"]
    assert event["summary"].startswith(
        "Panne du camion LT-001-AA (tournée 1) à 09:00, position estimée entre ST-01"
    )
    # Retrouvé par la tournée d'origine comme par la tournée de remplacement.
    by_trip = (
        await client.get("/events", params={"day": DAY.isoformat(), "trip_id": trip1["id"]}, headers=headers)
    ).json()
    assert event["id"] in {e["id"] for e in by_trip["items"]}
