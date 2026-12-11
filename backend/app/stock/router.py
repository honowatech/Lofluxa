"""API du stock (addendum V2, `docs/CONTRATS.md` §9.2).

Lecture : tout rôle authentifié. Inventaires et réceptions : `supply` ; annulation (RS-05) : `supply`,
`dispatcher` ; `admin` passe partout.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.core.deps import CurrentUser, Page, PageDep, SessionDep, require_roles
from app.core.enums import Role, StockMovementKind
from app.core.errors import NotFoundError, ValidationAppError
from app.core.time import utcnow
from app.referentials.models import Depot, Product, Station, Truck, TruckCompartment
from app.stock import service
from app.stock.models import StockMovement
from app.stock.schemas import (
    OnBoardOut,
    StockCancelIn,
    StockCountIn,
    StockCountOut,
    StockDepotOut,
    StockMovementOut,
    StockReceiptConfirmIn,
    StockReceiptIn,
)
from app.users.models import User

router = APIRouter(tags=["stock"])


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _utc(value: datetime | None, field: str) -> datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is None:
        raise ValidationAppError(
            "L'heure doit porter un fuseau (UTC).", details=[{"field": field, "message": "Fuseau manquant."}]
        )
    return value


async def _labels(session) -> dict:
    compartments = (await session.execute(select(TruckCompartment.id, TruckCompartment.position))).all()
    return {
        "depots": dict((await session.execute(select(Depot.id, Depot.code))).all()),
        "products": dict((await session.execute(select(Product.id, Product.code))).all()),
        "trucks": dict((await session.execute(select(Truck.id, Truck.plate))).all()),
        "stations": dict((await session.execute(select(Station.id, Station.code))).all()),
        "compartments": dict(compartments),
        "users": dict((await session.execute(select(User.id, User.full_name))).all()),
    }


def movement_out(m: StockMovement, labels: dict) -> StockMovementOut:
    return StockMovementOut(
        id=m.id,
        kind=m.kind,
        status=m.status,
        occurred_at=m.occurred_at,
        created_at=m.created_at,
        product_id=m.product_id,
        product_code=labels["products"].get(m.product_id, ""),
        volume_l=float(m.volume_l),
        depot_id=m.depot_id,
        depot_code=labels["depots"].get(m.depot_id),
        origin_depot_code=labels["depots"].get(m.origin_depot_id),
        truck_id=m.truck_id,
        truck_plate=labels["trucks"].get(m.truck_id),
        compartment_position=labels["compartments"].get(m.compartment_id),
        to_truck_plate=labels["trucks"].get(m.to_truck_id),
        to_compartment_position=labels["compartments"].get(m.to_compartment_id),
        station_code=labels["stations"].get(m.station_id),
        trip_id=m.trip_id,
        event_id=m.event_id,
        cancels_id=m.cancels_id,
        reason=m.reason,
        variance_l=_f(m.variance_l),
        actor_name=labels["users"].get(m.created_by),
    )


async def _one(session, movement: StockMovement) -> StockMovementOut:
    await session.refresh(movement, ["created_at"])
    return movement_out(movement, await _labels(session))


@router.get("/stock/depots", response_model=Page[StockDepotOut])
async def list_depot_stocks(
    session: SessionDep,
    _: CurrentUser,
    page: PageDep,
    at: datetime | None = None,
    depot_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
) -> Page[StockDepotOut]:
    """Trois stocks par (dépôt, produit) ayant au moins un mouvement, à `at` (défaut : maintenant)."""
    moment = _utc(at, "at")
    labels = await _labels(session)
    views = [
        v
        for v in await service.depot_stocks(session, moment)
        if (depot_id is None or v.depot_id == depot_id) and (product_id is None or v.product_id == product_id)
    ]
    views.sort(key=lambda v: (labels["depots"].get(v.depot_id, ""), labels["products"].get(v.product_id, "")))
    items = [
        StockDepotOut(
            depot_id=v.depot_id,
            depot_code=labels["depots"].get(v.depot_id, ""),
            product_id=v.product_id,
            product_code=labels["products"].get(v.product_id, ""),
            at=v.at,
            movable_l=_f(v.movable_l),
            in_transit_l=float(v.in_transit_l),
            real_l=_f(v.real_l),
            last_count_at=v.last_count_at,
            last_count_variance_l=_f(v.last_count_variance_l),
            planned_receipts_l=float(v.planned_receipts_l),
        )
        for v in views
    ]
    return Page[StockDepotOut](
        items=items[page.offset : page.offset + page.limit],
        total=len(items),
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/stock/movements", response_model=Page[StockMovementOut])
async def list_movements(
    session: SessionDep,
    _: CurrentUser,
    page: PageDep,
    depot_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    truck_id: uuid.UUID | None = None,
    kind: StockMovementKind | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
) -> Page[StockMovementOut]:
    """Registre des mouvements, du plus récent au plus ancien. `depot_id` : dépôt concerné (inventaire,
    réception, chargement, retour) ou dépôt d'origine du produit en transit ; `truck_id` : camion émetteur
    ou destinataire ; `from` / `to` : bornes incluses sur `occurred_at`."""
    conditions = []
    if depot_id is not None:
        conditions.append((StockMovement.depot_id == depot_id) | (StockMovement.origin_depot_id == depot_id))
    if product_id is not None:
        conditions.append(StockMovement.product_id == product_id)
    if truck_id is not None:
        conditions.append((StockMovement.truck_id == truck_id) | (StockMovement.to_truck_id == truck_id))
    if kind is not None:
        conditions.append(StockMovement.kind == kind)
    if from_ is not None:
        conditions.append(StockMovement.occurred_at >= _utc(from_, "from"))
    if to is not None:
        conditions.append(StockMovement.occurred_at <= _utc(to, "to"))
    total = (
        await session.execute(select(func.count()).select_from(StockMovement).where(*conditions))
    ).scalar_one()
    rows = (
        await session.execute(
            select(StockMovement)
            .where(*conditions)
            .order_by(StockMovement.occurred_at.desc(), StockMovement.seq.desc())
            .offset(page.offset)
            .limit(page.limit)
        )
    ).scalars()
    labels = await _labels(session)
    return Page[StockMovementOut](
        items=[movement_out(m, labels) for m in rows], total=total, limit=page.limit, offset=page.offset
    )


async def _check_depot_product(session, depot_id: uuid.UUID, product_id: uuid.UUID) -> None:
    depot = await session.get(Depot, depot_id)
    if depot is None or depot.deleted_at is not None:
        raise NotFoundError("Dépôt introuvable.", details=[{"depot_id": str(depot_id)}])
    product = await session.get(Product, product_id)
    if product is None or product.deleted_at is not None:
        raise NotFoundError("Produit introuvable.", details=[{"product_id": str(product_id)}])


@router.post(
    "/stock/counts", response_model=StockCountOut, dependencies=[Depends(require_roles(Role.SUPPLY))]
)
async def post_count(payload: StockCountIn, session: SessionDep, _: CurrentUser) -> StockCountOut:
    """Inventaire du stock déplaçable (RS-01) ; renvoie l'écart d'inventaire (RS-02). Jamais refusé parce que
    la valeur est inférieure au produit déjà chargé (RS-08)."""
    await _check_depot_product(session, payload.depot_id, payload.product_id)
    movement_id, variance = await service.record_count(
        session,
        payload.depot_id,
        payload.product_id,
        Decimal(str(payload.movable_l)),
        _utc(payload.occurred_at, "occurred_at"),
    )
    return StockCountOut(movement_id=movement_id, variance_l=_f(variance))


@router.post(
    "/stock/receipts",
    response_model=StockMovementOut,
    status_code=201,
    dependencies=[Depends(require_roles(Role.SUPPLY))],
)
async def post_receipt(payload: StockReceiptIn, session: SessionDep, _: CurrentUser) -> StockMovementOut:
    """Réception prévue (RS-03) : compte dans les projections à partir de `expected_at`."""
    await _check_depot_product(session, payload.depot_id, payload.product_id)
    receipt = await service.plan_receipt(
        session,
        payload.depot_id,
        payload.product_id,
        Decimal(str(payload.volume_l)),
        _utc(payload.expected_at, "expected_at"),
    )
    return await _one(session, receipt)


@router.post(
    "/stock/receipts/{movement_id}/confirm",
    response_model=StockMovementOut,
    dependencies=[Depends(require_roles(Role.SUPPLY))],
)
async def confirm_receipt(
    movement_id: uuid.UUID, payload: StockReceiptConfirmIn, session: SessionDep, _: CurrentUser
) -> StockMovementOut:
    """Confirmation d'une réception prévue avec le volume réel : elle entre dans le déplaçable (RS-03)."""
    receipt = await service.confirm_receipt(
        session, movement_id, Decimal(str(payload.volume_l)), _utc(payload.occurred_at, "occurred_at")
    )
    return await _one(session, receipt)


@router.post(
    "/stock/movements/{movement_id}/cancel",
    response_model=StockMovementOut,
    dependencies=[Depends(require_roles(Role.SUPPLY, Role.DISPATCHER))],
)
async def cancel_movement(
    movement_id: uuid.UUID, payload: StockCancelIn, session: SessionDep, _: CurrentUser
) -> StockMovementOut:
    """Annulation d'un mouvement (RS-05) : renvoie le mouvement `adjustment` créé."""
    adjustment = await service.cancel_movement(session, movement_id, payload.reason)
    return await _one(session, adjustment)


@router.get("/stock/on-board", response_model=Page[OnBoardOut])
async def list_on_board(
    session: SessionDep,
    _: CurrentUser,
    page: PageDep,
    at: datetime | None = None,
    truck_id: uuid.UUID | None = None,
    unsettled: bool | None = None,
) -> Page[OnBoardOut]:
    """Produit en transit par compartiment à l'instant `at` (RS-10) ; `unsettled=true` : non soldé (RS-12)."""
    labels = await _labels(session)
    lines = [
        line
        for line in await service.on_board(session, _utc(at, "at"), truck_id=truck_id)
        if unsettled is None or line.unsettled == unsettled
    ]
    lines.sort(
        key=lambda x: (labels["trucks"].get(x.truck_id, ""), labels["compartments"].get(x.compartment_id, 0))
    )
    items = [
        OnBoardOut(
            truck_id=line.truck_id,
            truck_plate=labels["trucks"].get(line.truck_id, ""),
            compartment_id=line.compartment_id,
            compartment_position=labels["compartments"].get(line.compartment_id, 0),
            product_id=line.product_id,
            product_code=labels["products"].get(line.product_id, ""),
            origin_depot_id=line.origin_depot_id,
            origin_depot_code=labels["depots"].get(line.origin_depot_id),
            volume_l=float(line.volume_l),
            since=line.since,
            trip_id=line.trip_id,
            unsettled=line.unsettled,
        )
        for line in lines
    ]
    return Page[OnBoardOut](
        items=items[page.offset : page.offset + page.limit],
        total=len(items),
        limit=page.limit,
        offset=page.offset,
    )
