# ruff: noqa: F811  (fixtures pytest importées puis reçues en paramètre)
"""Vue Fleet (écrans Chargement et Suivi) : deux plans publiés en version 1 le même jour.

Écart E3 de `docs/DEMO.md` (question L15-23) : chaque tournée porte le libellé d'affichage de son plan
(`plan_display_label`, le même que le sélecteur de l'écran Plan) et dit s'il est en vigueur.
"""

from decimal import Decimal

from app.core.enums import OrderPriority, OrderStatus
from app.orders.models import Order
from app.planning import service
from tests.integration.planning.conftest import (  # noqa: F401
    auth_headers,
    dispatcher,
    fakes,
    plan,
    world,
)


async def test_E3_deux_plans_publies_en_version_1_distingues(client, auth_headers, db, world, plan, fakes):
    headers = await auth_headers()
    day = world.day.isoformat()
    await client.post(f"/plans/{plan.id}/publish", headers=headers)

    # Un seul plan publié : libellé simple, en vigueur.
    listed = (await client.get("/loadings", params={"day": day}, headers=headers)).json()["items"]
    labels = {(i["plan_display_label"], i["plan_is_current"]) for i in listed}
    assert labels == {("Plan du jour — version 1", True)}

    # Second plan du jour, pour une commande confirmée après la publication, publié à son tour.
    db.add(
        Order(
            day=world.day,
            station_id=world.stations["ST-02"].id,
            product_id=world.products["SUPER"].id,
            requested_l=Decimal("3000"),
            priority=OrderPriority.NORMAL,
            status=OrderStatus.CONFIRMED,
        )
    )
    await db.flush()
    second = await service.run_compute(db, world.day)
    await db.commit()
    response = await client.post(f"/plans/{second.id}/publish", headers=headers)
    assert response.status_code == 200, response.text

    listed = (await client.get("/loadings", params={"day": day}, headers=headers)).json()["items"]
    by_plan = {
        i["plan_id"]: (i["plan_version"], i["plan_display_label"], i["plan_is_current"]) for i in listed
    }
    assert by_plan == {
        str(plan.id): (1, "Plan n° 1 du jour — version 1", True),
        str(second.id): (1, "Plan n° 2 du jour — version 1", True),
    }
    # Les deux « Tournée 1 » se distinguent par leur plan.
    firsts = [i for i in listed if i["seq"] == 1]
    assert len(firsts) == 2 and len({i["plan_display_label"] for i in firsts}) == 2

    # Même libellé dans la réponse d'un changement de statut (écran Suivi après une saisie).
    trip = next(i for i in listed if i["plan_id"] == str(second.id))
    response = await client.put(f"/trips/{trip['id']}/status", json={"status": "at_depot"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["plan_display_label"] == "Plan n° 2 du jour — version 1"
    assert response.json()["plan_is_current"] is True
