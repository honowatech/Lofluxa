"""Indisponibilités avec début et fin (RJ-02, lot V5) et combinaison avec les saisies du jour."""

from datetime import UTC, datetime, timedelta

import pytest

from app.availability import periods
from app.availability.service import load_day_resources
from app.core.enums import UnavailabilityKind
from app.core.errors import ConflictError, NotFoundError
from app.core.time import local_midnight_utc
from app.events.models import Event
from app.planning import service as planning_service
from tests.integration.orders.factories import DAY, make_depot, make_driver, make_truck

D0, D1, D2, D3 = (DAY + timedelta(days=n) for n in range(4))


def _at(day, hour: int, minute: int = 0) -> datetime:
    """Heure locale (Africa/Douala) du jour → UTC."""
    return local_midnight_utc(day) + timedelta(hours=hour, minutes=minute)


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


async def _truck_rows(client, headers, day) -> dict[str, dict]:
    response = await client.get("/availability/trucks", params={"day": day.isoformat()}, headers=headers)
    assert response.status_code == 200, response.text
    return {row["plate"]: row for row in response.json()["items"]}


async def test_RJ_02_camion_en_panne_indisponible_plusieurs_jours_jusqu_a_la_remise_en_service(
    client, db, auth_headers
):
    """Panne à 10 h le jour 0 (période ouverte, comme le fera la déclaration de panne du lot V4) :
    indisponible les jours 0, 1, 2 — pas seulement le jour de la panne (RP-06) ; remise en service le
    jour 2 à 15 h : le jour 2 reste indisponible (journée entamée), le jour 3 redevient affectable."""
    broken = await make_truck(db, "LT-001-AA")
    await make_truck(db, "LT-002-BB")
    event = Event(day=D0, type="truck_breakdown", payload={}, occurred_at=_at(D0, 10))
    db.add(event)
    await db.commit()

    period = await periods.open_period(
        db, "truck", broken.id, _at(D0, 10), "Boîte de vitesses", event_id=event.id
    )
    assert period.kind == UnavailabilityKind.BREAKDOWN and period.ends_at is None
    # Deuxième déclaration de la même panne : idempotente.
    again = await periods.open_period(db, "truck", broken.id, _at(D1, 8), "Boîte de vitesses", event.id)
    assert again.id == period.id
    await db.commit()

    headers = await auth_headers("dispatcher")
    for day in (D0, D1, D2, D3 + timedelta(days=30)):
        row = (await _truck_rows(client, headers, day))["LT-001-AA"]
        assert row["available_today"] is False, day
        assert row["assignable"] is False and row["rule_code"] == "RM-04"
        assert row["day_source"] == "period" and row["period_id"] == str(period.id)
        assert row["day_reason"] == "Panne : Boîte de vitesses (sans fin connue)"
        assert row["period_ends_at"] is None
    assert (await _truck_rows(client, headers, D1))["LT-002-BB"]["assignable"] is True
    # La veille de la panne : disponible.
    before = (await _truck_rows(client, headers, D0 - timedelta(days=1)))["LT-001-AA"]
    assert before["available_today"] is True and before["day_source"] is None

    closed = await periods.close_period(db, "truck", broken.id, _at(D2, 15))
    assert closed.id == period.id
    await db.commit()
    with pytest.raises(NotFoundError):
        await periods.close_period(db, "truck", broken.id, _at(D2, 16))

    assert (await _truck_rows(client, headers, D1))["LT-001-AA"]["assignable"] is False
    day2 = (await _truck_rows(client, headers, D2))["LT-001-AA"]
    assert day2["assignable"] is False
    assert day2["day_reason"] == "Panne : Boîte de vitesses (jusqu'au 14/01/2027 15:00)"
    assert day2["period_ends_at"] == "2027-01-14T14:00:00Z"
    day3 = (await _truck_rows(client, headers, D3))["LT-001-AA"]
    assert day3["assignable"] is True and day3["day_source"] is None and day3["period_id"] is None

    # Le moteur voit la même chose (le problème du jour passe par `load_day_resources`).
    await make_depot(db)
    problem_d1 = await planning_service.build_problem(db, D1)
    problem_d3 = await planning_service.build_problem(db, D3)
    assert {t.plate: t.available_today for t in problem_d1.trucks}["LT-001-AA"] is False
    assert {t.plate: t.available_today for t in problem_d3.trucks}["LT-001-AA"] is True


async def test_RJ_02_la_saisie_du_jour_l_emporte_sur_la_periode(client, db, auth_headers):
    truck = await make_truck(db, "LT-001-AA")
    driver = await make_driver(db, "Paul Essomba")
    headers = await auth_headers("dispatcher")
    created = await client.post(
        "/availability/periods",
        json={
            "resource": "truck",
            "resource_id": str(truck.id),
            "starts_at": _utc(_at(D0, 0)),
            "ends_at": _utc(_at(D3, 0)),
            "kind": "maintenance",
            "reason": "Révision des 100 000 km",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["label"] == "LT-001-AA" and created.json()["open"] is False

    # Le jour 1, le camion sort plus tôt de l'atelier : la saisie du jour le rend disponible ce jour-là.
    put = await client.put(
        "/availability/trucks",
        params={"day": D1.isoformat()},
        json={"items": [{"truck_id": str(truck.id), "available": True}]},
        headers=headers,
    )
    assert put.status_code == 200, put.text
    row = put.json()[0]
    assert row["available_today"] is True and row["assignable"] is True
    assert row["day_source"] == "daily" and row["period_id"] == created.json()["id"]
    # Les autres jours de la période restent indisponibles.
    for day in (D0, D2):
        assert (await _truck_rows(client, headers, day))["LT-001-AA"]["day_source"] == "period"
    # Une fois disponible le jour 1, il peut recevoir un chauffeur ce jour-là (RM-04 levé).
    assigned = await client.put(
        "/availability/drivers",
        params={"day": D1.isoformat()},
        json={"items": [{"driver_id": str(driver.id), "truck_id": str(truck.id)}]},
        headers=headers,
    )
    assert assigned.status_code == 200, assigned.text
    refused = await client.put(
        "/availability/drivers",
        params={"day": D2.isoformat()},
        json={"items": [{"driver_id": str(driver.id), "truck_id": str(truck.id)}]},
        headers=headers,
    )
    assert refused.status_code == 409 and refused.json()["details"][0]["rule_code"] == "RM-04"

    # Inversement, hors période, une saisie « indisponible » vaut pour le seul jour saisi.
    marked = await client.put(
        "/availability/trucks",
        params={"day": D3.isoformat()},
        json={"items": [{"truck_id": str(truck.id), "available": False, "reason": "Contrôle"}]},
        headers=headers,
    )
    assert marked.json()[0]["day_source"] == "daily" and marked.json()[0]["day_reason"] == "Contrôle"
    assert (await _truck_rows(client, headers, D3 + timedelta(days=1)))["LT-001-AA"]["assignable"] is True
    # Démarquer hors période ne laisse aucune saisie du jour (comportement F2.2 inchangé).
    unmarked = await client.put(
        "/availability/trucks",
        params={"day": D3.isoformat()},
        json={"items": [{"truck_id": str(truck.id), "available": True}]},
        headers=headers,
    )
    assert unmarked.json()[0]["day_source"] is None


async def test_RJ_02_chauffeur_en_conge_et_api_des_periodes(client, db, auth_headers):
    driver = await make_driver(db, "Paul Essomba")
    await make_driver(db, "Alain Ngono")
    headers = await auth_headers("dispatcher")
    body = {
        "resource": "driver",
        "resource_id": str(driver.id),
        "starts_at": _utc(_at(D1, 0)),
        "kind": "leave",
        "reason": "Congé annuel",
    }
    created = await client.post("/availability/periods", json=body, headers=headers)
    assert created.status_code == 201, created.text
    period = created.json()
    assert (period["open"], period["kind_label"], period["label"]) == (True, "Congé", "Paul Essomba")

    # Chevauchement refusé ; le manager ne déclare pas d'indisponibilité.
    overlap = await client.post(
        "/availability/periods", json={**body, "starts_at": _utc(_at(D2, 0))}, headers=headers
    )
    assert overlap.status_code == 409 and overlap.json()["code"] == "period_overlap"
    forbidden = await client.post("/availability/periods", json=body, headers=await auth_headers("manager"))
    assert forbidden.status_code == 403

    drivers = await client.get("/availability/drivers", params={"day": D2.isoformat()}, headers=headers)
    rows = {r["full_name"]: r for r in drivers.json()["items"]}
    assert rows["Paul Essomba"]["assignable"] is False
    assert rows["Paul Essomba"]["day_reason"] == "Congé : Congé annuel (sans fin connue)"
    assert rows["Alain Ngono"]["assignable"] is True
    resources = await load_day_resources(db, D2)
    assert {d.driver.full_name: d.assignable for d in resources.drivers} == {
        "Alain Ngono": True,
        "Paul Essomba": False,
    }

    # Retour fixé au jour 3 : lecture par plage de jours et par ressource.
    patched = await client.patch(
        f"/availability/periods/{period['id']}", json={"ends_at": _utc(_at(D3, 0))}, headers=headers
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["open"] is False and patched.json()["ends_at"] == _utc(_at(D3, 0))
    listing = await client.get(
        "/availability/periods",
        params={"resource": "driver", "from": D3.isoformat(), "to": D3.isoformat()},
        headers=await auth_headers("manager"),
    )
    assert listing.json()["total"] == 0  # fin exclue : le jour 3 est libre
    listing = await client.get(
        "/availability/periods",
        params={"resource": "driver", "id": str(driver.id), "from": D0.isoformat(), "to": D2.isoformat()},
        headers=headers,
    )
    assert [p["id"] for p in listing.json()["items"]] == [period["id"]]
    assert (await client.get("/availability/periods", params={"resource": "truck"}, headers=headers)).json()[
        "total"
    ] == 0
    bad = await client.patch(
        f"/availability/periods/{period['id']}", json={"ends_at": _utc(_at(D0, 0))}, headers=headers
    )
    assert bad.status_code == 422


async def test_RJ_02_combinaison_regle_pure():
    period = periods.UnavailabilityPeriod(
        truck_id=None, kind=UnavailabilityKind.BREAKDOWN, starts_at=_at(D0, 10), ends_at=None, reason=None
    )
    assert periods.combine_day_status(None, None, None) == periods.DayStatus(True, None, None)
    from_period = periods.combine_day_status(None, None, period)
    assert (from_period.available, from_period.source, from_period.reason) == (
        False,
        "period",
        "Panne (sans fin connue)",
    )
    daily = periods.combine_day_status(True, None, period)
    assert (daily.available, daily.source, daily.period) == (True, "daily", period)
    assert periods.combine_day_status(False, "Contrôle", None).reason == "Contrôle"


async def test_RJ_02_ouverture_refusee_si_chevauchement_d_une_periode_bornee(db):
    truck = await make_truck(db, "LT-001-AA")
    await periods.open_period(
        db, "truck", truck.id, _at(D0, 8), "Vidange", kind=UnavailabilityKind.MAINTENANCE, end=_at(D0, 18)
    )
    with pytest.raises(ConflictError):
        await periods.open_period(db, "truck", truck.id, _at(D0, 12), "Panne")
    # Après la fin de la maintenance : nouvelle période possible.
    later = await periods.open_period(db, "truck", truck.id, _at(D0, 18), "Panne")
    assert later.kind == UnavailabilityKind.OTHER
