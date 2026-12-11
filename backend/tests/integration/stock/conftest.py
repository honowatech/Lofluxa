"""Outillage des tests du registre de stock (lot V1).

Réutilise la tournée de `tests/integration/loading/factory.py` (jour J = 12/01/2027, dépôt SCDP-DLA, camion à
trois compartiments : Super 10 000, Super 10 000, Gasoil 5 000 ; deux arrêts).
"""

from decimal import Decimal

import pytest_asyncio

from app.core.enums import StockMovementKind
from app.stock import service
from app.stock.service import MovementIn
from tests.integration.loading.factory import TripScenario, at, make_trip_scenario


@pytest_asyncio.fixture
async def scenario(db, products) -> TripScenario:
    return await make_trip_scenario(db, products)


async def count(db, scenario: TripScenario, code: str, liters, hour: int = 4, minute: int = 0, day=None):
    kwargs = {"day": day} if day else {}
    return await service.record_count(
        db, scenario.depot.id, scenario.products[code].id, Decimal(str(liters)), at(hour, minute, **kwargs)
    )


async def load(
    db, scenario: TripScenario, index: int, code: str, liters, hour: int = 7, *, depot=None, trip=None
):
    return await service.record_movement(
        db,
        MovementIn(
            kind=StockMovementKind.LOADING,
            product_id=scenario.products[code].id,
            volume_l=Decimal(str(liters)),
            occurred_at=at(hour),
            depot_id=(depot or scenario.depot).id,
            truck_id=scenario.truck.id,
            compartment_id=scenario.compartments[index].id,
            trip_id=(trip or scenario.trip).id,
        ),
    )
