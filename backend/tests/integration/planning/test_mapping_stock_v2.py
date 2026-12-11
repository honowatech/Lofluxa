"""`mapping.py` et le module de stock V2 (lot V1 simulé, CONTRATS §9.3) : déplaçable projeté (RS-09),
produit à bord et position des camions (RJ-03), persistance des tournées hors dépôt (RP-02, RP-03)."""

from __future__ import annotations

import uuid
from datetime import time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.core.geo import latlon
from app.core.time import seconds_to_utc
from app.planning import checking, mapping, service
from app.planning.checking import load_plan
from app.planning.domain import DAY_S, CompartmentLoadD
from app.stock import service as stock_service
from app.stock.service import OnBoardLine

DOUALA = ZoneInfo("Africa/Douala")


class FakeStock:
    """Doublure de `projected_movable` et `on_board` : valeurs choisies, appels enregistrés."""

    def __init__(self, monkeypatch, values: dict, on_board: list[OnBoardLine] | None = None) -> None:
        self.values = values  # (depot_id, product_id, « first » | « end ») → Decimal | None
        self.lines = on_board or []
        self.calls: list[tuple] = []
        monkeypatch.setattr(stock_service, "projected_movable", self.projected_movable)
        monkeypatch.setattr(stock_service, "on_board", self.on_board)

    async def projected_movable(self, session, depot_id, product_id, at, *, exclude_plan_ids=None):
        self.calls.append((depot_id, product_id, at, frozenset(exclude_plan_ids or ())))
        # Fin du jour J (minuit local suivant) ou départ du premier chargement possible.
        key = "end" if at.astimezone(DOUALA).time() == time(0, 0) else "first"
        return self.values.get((depot_id, product_id, key))

    async def on_board(self, session, at, *, truck_id=None):
        self.calls.append(("on_board", at))
        return list(self.lines)


def _first_and_end(world):
    """Instants attendus : départ du premier chargement (06:00 + 90 min + 45 min) et minuit suivant."""
    first = seconds_to_utc(world.day, 6 * 3600 + (90 + 45) * 60, "Africa/Douala")
    end = seconds_to_utc(world.day, DAY_S, "Africa/Douala")
    return first, end


async def test_RS_09_deplacable_projete_transmis_au_moteur_sans_double_compte(
    db, world, plan, fakes, dispatcher, monkeypatch
):
    depot, super_, gasoil = world.depot.id, world.products["SUPER"].id, world.products["GASOIL"].id
    fake = FakeStock(
        monkeypatch,
        {
            (depot, super_, "first"): Decimal("40000"),
            (depot, super_, "end"): Decimal("25000"),  # autres plans : chargements plus tard dans la journée
            (depot, gasoil, "first"): Decimal("30000"),
            (depot, gasoil, "end"): Decimal("35000"),  # réception prévue après le premier chargement
        },
    )
    # Le plan du jour est publié : ses tournées sont figées pour le second calcul, déjà déduites du
    # déplaçable projeté — elles ne doivent pas l'être une seconde fois (ex. `committed_depot_volumes`).
    await service.publish_plan(db, plan.id)
    fake.calls.clear()
    problem, _ = await service._day_problem(db, world.day)

    assert problem.depot_stocks[(str(depot), str(super_))] == 25000.0
    assert problem.depot_stocks[(str(depot), str(gasoil))] == 30000.0
    assert set(problem.depot_stocks) == {(str(depot), str(super_)), (str(depot), str(gasoil))}
    first, end = _first_and_end(world)
    moments = {call[2] for call in fake.calls if call[0] != "on_board"}
    assert moments == {first, end}
    # Nouveau calcul : aucune lignée exclue.
    assert all(call[3] == frozenset() for call in fake.calls if call[0] != "on_board")


async def test_RS_09_controle_d_un_plan_exclut_sa_lignee(db, world, plan, fakes, dispatcher, monkeypatch):
    depot, super_ = world.depot.id, world.products["SUPER"].id
    fake = FakeStock(monkeypatch, {(depot, super_, "first"): Decimal("123456")})
    await service.publish_plan(db, plan.id)
    second = await service.new_version(db, plan.id, reason="Test RS-09")
    fake.calls.clear()
    loaded = await load_plan(db, second.id)
    problem, _ = await checking.plan_context(db, loaded)

    assert problem.depot_stocks == {(str(depot), str(super_)): 123456.0}
    lineage = {plan.id, second.id}
    assert {call[3] for call in fake.calls if call[0] != "on_board"} == {frozenset(lineage)}


async def test_RJ_03_produit_a_bord_et_position_transmis_au_moteur(
    db, world, plan, fakes, dispatcher, monkeypatch
):
    truck = world.trucks["LT-001-AA"]
    compartment = next(c for c in truck.compartments if c.position == 1)
    trip_row = (await load_plan(db, plan.id)).trips[0]
    line = OnBoardLine(
        truck_id=truck.id,
        compartment_id=compartment.id,
        product_id=world.products["GASOIL"].id,
        origin_depot_id=world.depot.id,
        volume_l=Decimal("5000"),
        since=seconds_to_utc(world.day - timedelta(days=1), 8 * 3600, "Africa/Douala"),
        trip_id=trip_row.id,
        unsettled=False,
    )
    fake = FakeStock(monkeypatch, {}, [line])
    problem, _ = await service._day_problem(db, world.day)

    assert problem.on_board == {
        str(truck.id): [CompartmentLoadD(str(compartment.id), str(world.products["GASOIL"].id), 5000.0)]
    }
    # Le camion est rentré au dépôt de la dernière tournée qui portait le produit.
    assert problem.truck_positions == {str(truck.id): latlon(world.depot.location)}
    assert ("on_board", seconds_to_utc(world.day, 6 * 3600, "Africa/Douala")) in fake.calls
    # Stock non renseigné dans le module de stock : aucun couple transmis (avertissement RM-08).
    assert problem.depot_stocks == {}


async def test_sans_module_de_stock_comportement_mvp(db, world, plan, fakes, dispatcher):
    # Gabarits V1 (NotImplementedError) : stock saisi du jour, diminué des plans publiés (MVP).
    problem, _ = await service._day_problem(db, world.day)
    assert problem.depot_stocks[(str(world.depot.id), str(world.products["SUPER"].id))] == 200000.0
    assert problem.on_board == {} and problem.truck_positions == {}


async def test_RP_02_RP_03_tournee_hors_depot_persistee(db, world, plan, fakes, dispatcher):
    plan_id = plan.id
    loaded = await load_plan(db, plan_id)
    row = loaded.trips[0]
    tz_name = "Africa/Douala"
    trip = mapping.trip_to_domain(row, world.day, tz_name)
    assert (trip.start_location, trip.loads_at_depot, trip.transfer_at_start, trip.on_board) == (
        None,
        True,
        False,
        [],
    )

    compartment = next(iter(row.compartment_loads)).compartment_id
    product = next(iter(row.compartment_loads)).product_id
    trip.start_location = (4.061, 9.711)
    trip.loads_at_depot = False
    trip.transfer_at_start = True
    trip.on_board = [CompartmentLoadD(str(compartment), str(product), 4321.5)]
    mapping.apply_trip_schedule(row, trip, world.day, tz_name)
    await db.flush()
    db.expire_all()

    again = mapping.trip_to_domain((await load_plan(db, plan_id)).trips[0], world.day, tz_name)
    assert again.start_location == (4.061, 9.711)
    assert (again.loads_at_depot, again.transfer_at_start) == (False, True)
    assert again.on_board == [CompartmentLoadD(str(compartment), str(product), 4321.5)]

    # Une tournée créée depuis le domaine garde aussi ces champs.
    new_row = mapping.new_trip_row(again, world.day, tz_name, seq=99)
    assert latlon(new_row.start_location) == (4.061, 9.711)
    assert new_row.loads_at_depot is False and new_row.transfer_at_start is True
    assert new_row.on_board == [
        {"compartment_id": str(compartment), "product_id": str(product), "planned_l": 4321.5}
    ]
    assert isinstance(uuid.UUID(again.ref), uuid.UUID)
