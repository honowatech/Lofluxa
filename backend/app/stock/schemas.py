"""Schémas de l'API de stock (addendum V2, `docs/CONTRATS.md` §9.2). Volumes en litres observés (RS-04)."""

import uuid

from pydantic import BaseModel, Field

from app.core.enums import StockMovementKind, StockMovementStatus
from app.orders.schemas import UtcDatetime


class StockDepotOut(BaseModel):
    """Trois stocks d'un (dépôt, produit) à l'instant `at`. `movable_l` nul : aucun inventaire connu."""

    depot_id: uuid.UUID
    depot_code: str
    product_id: uuid.UUID
    product_code: str
    at: UtcDatetime
    movable_l: float | None
    in_transit_l: float
    real_l: float | None
    last_count_at: UtcDatetime | None
    last_count_variance_l: float | None
    planned_receipts_l: float


class StockMovementOut(BaseModel):
    id: uuid.UUID
    kind: StockMovementKind
    status: StockMovementStatus
    occurred_at: UtcDatetime
    created_at: UtcDatetime
    product_id: uuid.UUID
    product_code: str
    volume_l: float
    depot_id: uuid.UUID | None
    depot_code: str | None
    origin_depot_code: str | None
    truck_id: uuid.UUID | None
    truck_plate: str | None
    compartment_position: int | None
    to_truck_plate: str | None
    to_compartment_position: int | None
    station_code: str | None
    trip_id: uuid.UUID | None
    event_id: uuid.UUID | None
    cancels_id: uuid.UUID | None
    reason: str | None
    variance_l: float | None
    actor_name: str | None


class StockCountIn(BaseModel):
    depot_id: uuid.UUID
    product_id: uuid.UUID
    movable_l: float = Field(ge=0, description="Stock déplaçable constaté, en litres observés (RS-01)")
    occurred_at: UtcDatetime | None = Field(default=None, description="Moment constaté ; défaut : maintenant")


class StockCountOut(BaseModel):
    movement_id: uuid.UUID
    variance_l: float | None  # écart d'inventaire (RS-02) ; nul au premier inventaire


class StockReceiptIn(BaseModel):
    depot_id: uuid.UUID
    product_id: uuid.UUID
    volume_l: float = Field(gt=0)
    expected_at: UtcDatetime


class StockReceiptConfirmIn(BaseModel):
    volume_l: float = Field(gt=0, description="Volume réellement reçu")
    occurred_at: UtcDatetime


class StockCancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class OnBoardOut(BaseModel):
    truck_id: uuid.UUID
    truck_plate: str
    compartment_id: uuid.UUID
    compartment_position: int
    product_id: uuid.UUID
    product_code: str
    origin_depot_id: uuid.UUID | None
    origin_depot_code: str | None
    volume_l: float
    since: UtcDatetime
    trip_id: uuid.UUID | None
    unsettled: bool
