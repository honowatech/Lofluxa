"""Contrat du module de stock (addendum V2). Lot V1 propriétaire.

Registre des mouvements (`app/stock/models.py`) et trois stocks déduits par rejeu (`app/stock/ledger.py`) :
déplaçable par (dépôt, produit), en transit par compartiment (avec dépôt d'origine), réel = les deux.
Signatures du contrat : `docs/CONTRATS.md` §9. Unité : litres observés (RS-04). Heures : `datetime` avec
fuseau, UTC (RM-20). Aucune fonction ne valide la transaction (`flush` seulement).

Au-delà du contrat (utilisées par l'API et les appels du chargement) : `cancel_movement`, `replace_movements`,
`plan_receipt`, `confirm_receipt`, `planned_unloaded_l`, `sync_loading`, `sync_delivery`, `stock_alerts`,
`ledger_at`, `lineage_twins`.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import DateTime, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.db import new_id
from app.core.enums import (
    EventType,
    OnBoardOutcome,
    PlanKind,
    PlanStatus,
    Severity,
    StockMovementKind,
    StockMovementStatus,
    StopStatus,
    TripStatus,
)
from app.core.errors import ConflictError, NotFoundError, RuleViolationError, ValidationAppError
from app.core.settings_store import get_setting, load_params
from app.core.time import local_midnight_utc, to_local, utcnow
from app.events.models import Event
from app.loading.models import Loading
from app.planning.domain import CompartmentD
from app.planning.models import Plan, Stop, Trip, TripCompartmentLoad
from app.planning.violations.rules import compartment_accepts_product, compartment_accepts_volume
from app.referentials.models import Depot, Product, TruckCompartment
from app.stock.ledger import ZERO, Ledger, replay, sort_key
from app.stock.models import StockMovement


@dataclass(slots=True)
class DepotStockView:
    """Stocks d'un (dépôt, produit) à l'instant `at` (RS-01 à RS-03)."""

    depot_id: uuid.UUID
    product_id: uuid.UUID
    at: datetime
    movable_l: Decimal | None  # None : aucun inventaire connu (« stock non renseigné »)
    in_transit_l: Decimal  # produit chargé dans ce dépôt, encore en transit
    real_l: Decimal | None  # déplaçable + en transit ; None si déplaçable inconnu
    last_count_at: datetime | None
    last_count_variance_l: Decimal | None  # écart du dernier inventaire (RS-02)
    planned_receipts_l: Decimal = Decimal(0)  # réceptions prévues après `at` (RS-03)


@dataclass(slots=True)
class OnBoardLine:
    """Produit en transit dans un compartiment (RS-10)."""

    truck_id: uuid.UUID
    compartment_id: uuid.UUID
    product_id: uuid.UUID
    origin_depot_id: uuid.UUID
    volume_l: Decimal
    since: datetime  # chargement d'origine
    trip_id: uuid.UUID | None  # dernière tournée qui l'a porté
    unsettled: bool  # True : tournée terminée sans issue choisie (alerte RS-12)


@dataclass(slots=True)
class MovementIn:
    kind: StockMovementKind
    product_id: uuid.UUID
    volume_l: Decimal
    occurred_at: datetime
    depot_id: uuid.UUID | None = None  # origine ou destination dépôt
    truck_id: uuid.UUID | None = None
    compartment_id: uuid.UUID | None = None
    to_truck_id: uuid.UUID | None = None  # transfer
    to_compartment_id: uuid.UUID | None = None  # transfer
    station_id: uuid.UUID | None = None  # delivery
    status: StockMovementStatus = StockMovementStatus.DONE
    trip_id: uuid.UUID | None = None
    loading_line_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    cancels_id: uuid.UUID | None = None  # adjustment (RS-05)
    reason: str | None = None  # obligatoire pour loss et adjustment
    refs: dict = field(default_factory=dict)


# ── Outils internes ──────────────────────────────────────────────────────────

_REMOVALS = (
    StockMovementKind.DELIVERY,
    StockMovementKind.RETURN,
    StockMovementKind.TRANSFER,
    StockMovementKind.LOSS,
)
_CENT = Decimal("0.01")
_KIND_LABELS = {
    StockMovementKind.COUNT: "inventaire",
    StockMovementKind.RECEIPT: "réception",
    StockMovementKind.LOADING: "chargement",
    StockMovementKind.DELIVERY: "livraison",
    StockMovementKind.RETURN: "retour en cuve",
    StockMovementKind.TRANSFER: "transbordement",
    StockMovementKind.LOSS: "perte",
    StockMovementKind.ADJUSTMENT: "annulation",
}


def _liters(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _fmt(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " L"


def _violation(rule_code: str, message: str, **details: object) -> RuleViolationError:
    return RuleViolationError(
        message, [{"rule_code": rule_code, "message": message, **{k: str(v) for k, v in details.items()}}]
    )


async def _movements(session: AsyncSession, *, product_id: uuid.UUID | None = None) -> list[StockMovement]:
    """Mouvements réalisés (non annulés), dans l'ordre du registre."""
    stmt = select(StockMovement).where(StockMovement.status == StockMovementStatus.DONE)
    if product_id is not None:
        stmt = stmt.where(StockMovement.product_id == product_id)
    rows = (await session.execute(stmt.order_by(StockMovement.occurred_at, StockMovement.seq))).scalars()
    return list(rows)


async def ledger_at(
    session: AsyncSession, at: datetime | None, *, product_id: uuid.UUID | None = None
) -> Ledger:
    """Rejeu du registre jusqu'à `at` (tout le registre si None)."""
    return replay(await _movements(session, product_id=product_id), until=at)


def _check_shape(m: MovementIn) -> None:
    """Champs obligatoires selon la nature (addendum V2, §2)."""
    required: dict[StockMovementKind, tuple[str, ...]] = {
        StockMovementKind.COUNT: ("depot_id",),
        StockMovementKind.RECEIPT: ("depot_id",),
        StockMovementKind.LOADING: ("depot_id", "truck_id", "compartment_id"),
        StockMovementKind.DELIVERY: ("truck_id", "compartment_id", "station_id"),
        StockMovementKind.RETURN: ("truck_id", "compartment_id", "depot_id"),
        StockMovementKind.TRANSFER: ("truck_id", "compartment_id", "to_truck_id", "to_compartment_id"),
        StockMovementKind.LOSS: ("truck_id", "compartment_id", "reason"),
        StockMovementKind.ADJUSTMENT: ("cancels_id", "reason"),
    }
    missing = [name for name in required[m.kind] if not getattr(m, name)]
    if missing:
        raise ValidationAppError(
            f"Mouvement « {_KIND_LABELS[m.kind]} » incomplet : {', '.join(missing)} obligatoire(s).",
            details=[
                {"field": name, "message": "Champ obligatoire pour cette nature de mouvement."}
                for name in missing
            ],
        )
    if m.occurred_at.tzinfo is None:
        raise ValidationAppError("L'heure du mouvement doit porter un fuseau (UTC).")
    if m.kind == StockMovementKind.COUNT:
        if m.volume_l < 0:
            raise ValidationAppError("Un inventaire ne peut pas être négatif.")
    elif m.volume_l <= 0:
        raise ValidationAppError("Le volume d'un mouvement doit être strictement positif.")
    if m.status == StockMovementStatus.CANCELLED:
        raise ValidationAppError("Un mouvement ne s'enregistre pas annulé : utiliser l'annulation (RS-05).")
    if m.status == StockMovementStatus.PLANNED and m.kind != StockMovementKind.RECEIPT:
        raise ValidationAppError("Seule une réception peut être prévue (RS-03).")
    if m.kind == StockMovementKind.TRANSFER and m.to_truck_id == m.truck_id:
        raise ValidationAppError("Un transbordement se fait vers un autre camion.")


async def _compartment(
    session: AsyncSession, truck_id: uuid.UUID, compartment_id: uuid.UUID
) -> TruckCompartment:
    compartment = await session.get(TruckCompartment, compartment_id)
    if compartment is None or compartment.truck_id != truck_id:
        raise NotFoundError(
            "Compartiment introuvable sur ce camion.",
            details=[{"truck_id": str(truck_id), "compartment_id": str(compartment_id)}],
        )
    return compartment


async def _check_receiving_compartment(
    session: AsyncSession,
    ledger: Ledger,
    truck_id: uuid.UUID,
    compartment: TruckCompartment,
    product_id: uuid.UUID,
    volume_l: Decimal,
    *,
    check_capacity: bool,
) -> None:
    """RM-06 (mono-produit : compartiment vide ou même produit), RM-07 (produit autorisé) et, pour un
    transbordement, RM-05 (capacité utile) sur le compartiment qui reçoit."""
    content = ledger.compartment_content(truck_id, compartment.id)
    current = content[0].product_id if content else None
    domain = CompartmentD(
        id=str(compartment.id),
        position=compartment.position,
        capacity_l=float(compartment.capacity_l),
        allowed_product_ids=frozenset(str(p) for p in compartment.allowed_product_ids)
        if compartment.allowed_product_ids is not None
        else None,
    )
    if current is not None and current != product_id:
        raise _violation(
            "RM-06",
            f"Le compartiment {compartment.position} contient déjà un autre produit : il doit être vide ou "
            "recevoir le même produit.",
            compartment_id=compartment.id,
        )
    if not compartment_accepts_product(domain, str(product_id)):
        raise _violation(
            "RM-07",
            f"Le compartiment {compartment.position} n'accepte pas ce produit.",
            compartment_id=compartment.id,
        )
    if check_capacity:
        already = float(sum((lot.volume_l for lot in content), ZERO))
        if not compartment_accepts_volume(domain, float(volume_l), await load_params(session), already):
            raise _violation(
                "RM-05",
                f"Capacité utile du compartiment {compartment.position} dépassée : "
                f"{_fmt(Decimal(str(already)))} déjà à bord + {_fmt(volume_l)}.",
                compartment_id=compartment.id,
            )


def _check_no_new_shortfall(before: Ledger, after: Ledger, label: str) -> None:
    known = {s.movement_id for s in before.shortfalls}
    new = [s for s in after.shortfalls if s.movement_id not in known]
    if new:
        missing = sum((s.missing_l for s in new), ZERO)
        raise _violation(
            "RS-06",
            f"{label} : produit en transit insuffisant dans le compartiment (manque {_fmt(missing)}).",
            missing_l=missing,
        )


def _row(m: MovementIn) -> StockMovement:
    return StockMovement(
        id=new_id(),
        kind=m.kind,
        status=m.status,
        occurred_at=m.occurred_at,
        product_id=m.product_id,
        volume_l=_liters(m.volume_l),
        depot_id=m.depot_id,
        truck_id=m.truck_id,
        compartment_id=m.compartment_id,
        to_truck_id=m.to_truck_id,
        to_compartment_id=m.to_compartment_id,
        station_id=m.station_id,
        trip_id=m.trip_id,
        loading_line_id=m.loading_line_id,
        delivery_id=m.delivery_id,
        event_id=m.event_id,
        cancels_id=m.cancels_id,
        reason=m.reason,
        refs={k: str(v) if isinstance(v, uuid.UUID | Decimal | datetime) else v for k, v in m.refs.items()},
    )


async def _validate_rows(
    session: AsyncSession, rows: list[StockMovement], *, cancelled: set[uuid.UUID] | None = None
) -> None:
    """Contrôle d'un lot d'écritures (mouvements réalisés `rows`, annulations `cancelled`) sur le registre :
    compartiments qui reçoivent (RM-05/06/07), transit suffisant pour chaque prélèvement, aucun prélèvement
    existant rendu impossible. Renseigne le dépôt d'origine des prélèvements."""
    cancelled = cancelled or set()
    existing = await _movements(session)
    kept = [m for m in existing if m.id not in cancelled]
    done = [r for r in rows if r.status == StockMovementStatus.DONE]
    for row in sorted(done, key=sort_key):
        if row.kind == StockMovementKind.LOADING:
            compartment = await _compartment(session, row.truck_id, row.compartment_id)
            ledger = replay([*kept, *[r for r in done if sort_key(r) < sort_key(row)]], until=row.occurred_at)
            await _check_receiving_compartment(
                session, ledger, row.truck_id, compartment, row.product_id, row.volume_l, check_capacity=False
            )
            row.origin_depot_id = row.depot_id
        elif row.kind in _REMOVALS:
            await _compartment(session, row.truck_id, row.compartment_id)
        if row.kind == StockMovementKind.TRANSFER:
            compartment = await _compartment(session, row.to_truck_id, row.to_compartment_id)
            ledger = replay([*kept, *[r for r in done if sort_key(r) < sort_key(row)]], until=row.occurred_at)
            await _check_receiving_compartment(
                session,
                ledger,
                row.to_truck_id,
                compartment,
                row.product_id,
                row.volume_l,
                check_capacity=True,
            )
    before = replay(existing)
    after = replay([*kept, *done])
    label = f"{_KIND_LABELS[StockMovementKind(done[0].kind)].capitalize()}" if done else "Annulation"
    _check_no_new_shortfall(before, after, label)
    for row in done:
        if row.kind in _REMOVALS:
            row.origin_depot_id = after.removal_origins.get(row.id)


# ── Écritures ────────────────────────────────────────────────────────────────


async def record_movement(session: AsyncSession, movement: MovementIn) -> uuid.UUID:
    """Enregistre un mouvement (contrôles : volume > 0, produit et compartiment compatibles, transit suffisant
    pour delivery / return / transfer / loss). Lève `RuleViolationError` sinon. Renvoie l'id du mouvement."""
    _check_shape(movement)
    if movement.kind == StockMovementKind.COUNT:
        movement_id, _ = await record_count(
            session, movement.depot_id, movement.product_id, movement.volume_l, movement.occurred_at
        )
        return movement_id
    if movement.kind == StockMovementKind.ADJUSTMENT:
        adjustment = await cancel_movement(
            session, movement.cancels_id, movement.reason or "", event_id=movement.event_id
        )
        return adjustment.id
    if await session.get(Product, movement.product_id) is None:
        raise NotFoundError("Produit introuvable.", details=[{"product_id": str(movement.product_id)}])
    row = _row(movement)
    await _validate_rows(session, [row])
    session.add(row)
    await session.flush()
    return row.id


async def record_count(
    session: AsyncSession,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    movable_l: Decimal,
    occurred_at: datetime,
) -> tuple[uuid.UUID, Decimal | None]:
    """Inventaire du déplaçable (RS-01). Renvoie (id du mouvement, écart d'inventaire RS-02 ou None)."""
    value = _liters(movable_l)
    if value < 0:
        raise ValidationAppError("Un inventaire ne peut pas être négatif.")
    if occurred_at.tzinfo is None:
        raise ValidationAppError("L'heure de l'inventaire doit porter un fuseau (UTC).")
    ledger = await ledger_at(session, occurred_at, product_id=product_id)
    state = ledger.depots.get((depot_id, product_id))
    # RS-02 : écart = valeur saisie − déplaçable calculé juste avant ; aucun au premier inventaire.
    variance = value - state.movable_l if state is not None and state.counted else None
    row = StockMovement(
        id=new_id(),
        kind=StockMovementKind.COUNT,
        status=StockMovementStatus.DONE,
        occurred_at=occurred_at,
        product_id=product_id,
        volume_l=value,
        depot_id=depot_id,
        variance_l=None if variance is None else _liters(variance),
        refs={},
    )
    session.add(row)
    await session.flush()
    return row.id, row.variance_l


async def cancel_movement(
    session: AsyncSession,
    movement_id: uuid.UUID,
    reason: str,
    *,
    occurred_at: datetime | None = None,
    event_id: uuid.UUID | None = None,
) -> StockMovement:
    """Annulation RS-05 : le mouvement passe `cancelled` et un mouvement `adjustment` le référence. Refusée si
    elle rendait impossible un prélèvement déjà enregistré (ex. annuler un chargement déjà livré)."""
    if not reason or not reason.strip():
        raise ValidationAppError("Le motif de l'annulation est obligatoire.")
    adjustments = await replace_movements(
        session, cancel_ids=[movement_id], new=[], reason=reason, event_id=event_id, occurred_at=occurred_at
    )
    return adjustments[0]


async def replace_movements(
    session: AsyncSession,
    *,
    cancel_ids: list[uuid.UUID],
    new: list[MovementIn],
    reason: str,
    occurred_at: datetime | None = None,
    event_id: uuid.UUID | None = None,
) -> list[StockMovement]:
    """Annule des mouvements et en écrit de nouveaux, contrôlés ensemble (ressaisie d'un bon de chargement ou
    d'une livraison, RS-05). Renvoie les mouvements `adjustment` puis les nouveaux mouvements."""
    originals: list[StockMovement] = []
    for movement_id in cancel_ids:
        original = await session.get(StockMovement, movement_id)
        if original is None:
            raise NotFoundError("Mouvement introuvable.", details=[{"movement_id": str(movement_id)}])
        if original.kind == StockMovementKind.ADJUSTMENT:
            raise ConflictError("Une annulation ne s'annule pas.", code="movement_not_cancellable")
        if original.status == StockMovementStatus.CANCELLED:
            raise ConflictError("Ce mouvement est déjà annulé.", code="movement_already_cancelled")
        originals.append(original)
    for m in new:
        _check_shape(m)
        if m.kind in (StockMovementKind.COUNT, StockMovementKind.ADJUSTMENT):
            raise ValidationAppError("Un remplacement ne porte ni inventaire ni annulation.")
    rows = [_row(m) for m in new]
    await _validate_rows(session, rows, cancelled={o.id for o in originals})

    now = occurred_at or utcnow()
    created: list[StockMovement] = []
    for original in originals:
        original.status = StockMovementStatus.CANCELLED
        created.append(
            StockMovement(
                id=new_id(),
                kind=StockMovementKind.ADJUSTMENT,
                status=StockMovementStatus.DONE,
                occurred_at=now,
                product_id=original.product_id,
                volume_l=original.volume_l if original.volume_l > 0 else _CENT,
                depot_id=original.depot_id,
                truck_id=original.truck_id,
                compartment_id=original.compartment_id,
                to_truck_id=original.to_truck_id,
                to_compartment_id=original.to_compartment_id,
                station_id=original.station_id,
                origin_depot_id=original.origin_depot_id,
                trip_id=original.trip_id,
                event_id=event_id,
                cancels_id=original.id,
                reason=reason.strip(),
                refs={"cancelled_kind": original.kind.value, "cancelled_volume_l": str(original.volume_l)},
            )
        )
    session.add_all([*created, *rows])
    await session.flush()
    return [*created, *rows]


async def plan_receipt(
    session: AsyncSession,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    volume_l: Decimal,
    expected_at: datetime,
) -> StockMovement:
    """Réception prévue (RS-03) : ne compte que dans les projections jusqu'à sa confirmation."""
    movement_id = await record_movement(
        session,
        MovementIn(
            kind=StockMovementKind.RECEIPT,
            product_id=product_id,
            volume_l=volume_l,
            occurred_at=expected_at,
            depot_id=depot_id,
            status=StockMovementStatus.PLANNED,
        ),
    )
    return await session.get(StockMovement, movement_id)


async def confirm_receipt(
    session: AsyncSession, movement_id: uuid.UUID, volume_l: Decimal, occurred_at: datetime
) -> StockMovement:
    """Confirmation d'une réception prévue (RS-03) avec le volume réel : elle devient « réalisée » et entre
    dans le déplaçable à `occurred_at`. La prévision (heure, volume) est conservée dans `refs` et l'audit."""
    receipt = await session.get(StockMovement, movement_id)
    if receipt is None or receipt.kind != StockMovementKind.RECEIPT:
        raise NotFoundError("Réception introuvable.")
    if receipt.status != StockMovementStatus.PLANNED:
        raise ConflictError("Seule une réception prévue se confirme.", code="receipt_not_planned")
    value = _liters(volume_l)
    if value <= 0:
        raise ValidationAppError("Le volume reçu doit être strictement positif.")
    if occurred_at.tzinfo is None:
        raise ValidationAppError("L'heure de réception doit porter un fuseau (UTC).")
    receipt.refs = {
        **(receipt.refs or {}),
        "expected_at": receipt.occurred_at.isoformat(),
        "expected_volume_l": str(receipt.volume_l),
    }
    receipt.volume_l, receipt.occurred_at, receipt.status = value, occurred_at, StockMovementStatus.DONE
    await session.flush()
    return receipt


# ── Lectures ─────────────────────────────────────────────────────────────────


async def _planned_receipts(session: AsyncSession) -> list[StockMovement]:
    rows = await session.execute(
        select(StockMovement).where(
            StockMovement.kind == StockMovementKind.RECEIPT,
            StockMovement.status == StockMovementStatus.PLANNED,
        )
    )
    return list(rows.scalars())


def _view(
    ledger: Ledger, planned: list[StockMovement], depot_id: uuid.UUID, product_id: uuid.UUID, at: datetime
) -> DepotStockView:
    state = ledger.depots.get((depot_id, product_id))
    transit = ledger.in_transit_by_origin().get((depot_id, product_id), ZERO)
    movable = state.movable_l if state is not None and state.counted else None
    return DepotStockView(
        depot_id=depot_id,
        product_id=product_id,
        at=at,
        movable_l=movable,
        in_transit_l=transit,
        real_l=None if movable is None else movable + transit,
        last_count_at=state.last_count_at if state else None,
        last_count_variance_l=state.last_count_variance_l if state else None,
        planned_receipts_l=sum(
            (
                r.volume_l
                for r in planned
                if r.depot_id == depot_id and r.product_id == product_id and r.occurred_at > at
            ),
            ZERO,
        ),
    )


async def depot_stock(
    session: AsyncSession, depot_id: uuid.UUID, product_id: uuid.UUID, at: datetime
) -> DepotStockView:
    """Stocks constatés à l'instant `at` (réceptions prévues exclues du déplaçable)."""
    ledger = await ledger_at(session, at, product_id=product_id)
    return _view(ledger, await _planned_receipts(session), depot_id, product_id, at)


async def depot_stocks(session: AsyncSession, at: datetime) -> list[DepotStockView]:
    """Tous les (dépôt, produit) ayant au moins un mouvement, à l'instant `at`."""
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for column in (StockMovement.depot_id, StockMovement.origin_depot_id):
        rows = await session.execute(
            select(column, StockMovement.product_id)
            .where(column.is_not(None), StockMovement.kind != StockMovementKind.ADJUSTMENT)
            .distinct()
        )
        pairs |= {(depot, product) for depot, product in rows}
    ledger = await ledger_at(session, at)
    planned = await _planned_receipts(session)
    return [_view(ledger, planned, depot, product, at) for depot, product in sorted(pairs, key=str)]


async def planned_unloaded_l(
    session: AsyncSession,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    at: datetime,
    *,
    exclude_plan_ids: set[uuid.UUID] | None = None,
    from_day: date | None = None,
) -> Decimal:
    """Σ volumes planifiés pas encore chargés (tournées `planned` / `at_depot` sans chargement enregistré) des
    plans calculés publiés, chargeant à ce dépôt ce produit au plus tard à `at` (heure d'arrivée au dépôt
    prévue, à défaut départ prévu, à défaut début du jour du plan). Tournées sans chargement au dépôt exclues
    (leurs lignes décrivent du produit déjà à bord). `from_day` : plans de ce jour ou après seulement
    (intégration V2, question V1-9 : un plan d'un jour antérieur jamais chargé est abandonné)."""
    loading_at = func.coalesce(
        Trip.planned_start_at, Trip.planned_depart_at, cast(Plan.day, DateTime(timezone=True))
    )
    stmt = (
        select(func.coalesce(func.sum(TripCompartmentLoad.planned_l), 0))
        .join(Trip, Trip.id == TripCompartmentLoad.trip_id)
        .join(Plan, Plan.id == Trip.plan_id)
        .outerjoin(Loading, Loading.trip_id == Trip.id)
        .where(
            Plan.status == PlanStatus.PUBLISHED,
            Plan.kind == PlanKind.COMPUTED,
            Trip.depot_id == depot_id,
            Trip.status.in_((TripStatus.PLANNED, TripStatus.AT_DEPOT)),
            Trip.loads_at_depot.is_(True),
            Loading.id.is_(None),
            TripCompartmentLoad.product_id == product_id,
            loading_at <= at,
        )
    )
    if from_day is not None:
        stmt = stmt.where(Plan.day >= from_day)
    if exclude_plan_ids:
        stmt = stmt.where(
            Plan.id.not_in(exclude_plan_ids),
            func.coalesce(Plan.root_plan_id, Plan.id).not_in(exclude_plan_ids),
        )
    return Decimal((await session.execute(stmt)).scalar_one())


async def projected_movable(
    session: AsyncSession,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    at: datetime,
    *,
    exclude_plan_ids: set[uuid.UUID] | None = None,
) -> Decimal | None:
    """Déplaçable projeté à `at` (RS-07) : constaté maintenant + réceptions prévues avant `at` − chargements
    planifiés non réalisés avant `at` des plans publiés (sauf `exclude_plan_ids`, la lignée contrôlée).
    None si aucun inventaire. Fonction unique de RM-08 V2, de l'alerte de pénurie (RS-08) et du moteur
    (RS-09).

    « Constaté » : rejeu des mouvements réalisés d'occurrence ≤ `at` (pour une date future : tout ce qui est
    déjà enregistré). Réceptions prévues : non confirmées, heure prévue ≤ `at` (en retard comprises).
    Chargements non réalisés : voir `planned_unloaded_l` (une tournée chargée a déjà quitté le déplaçable)."""
    view = await depot_stock(session, depot_id, product_id, at)
    if view.movable_l is None:
        return None
    receipts = sum(
        (
            r.volume_l
            for r in await _planned_receipts(session)
            if r.depot_id == depot_id and r.product_id == product_id and r.occurred_at <= at
        ),
        ZERO,
    )
    # Un chargement prévu d'un jour antérieur au dernier inventaire et jamais fait est abandonné : son produit
    # est dans l'inventaire (question V1-9, tranchée à l'intégration V2).
    from_day = to_local(view.last_count_at).date() if view.last_count_at is not None else None
    unloaded = await planned_unloaded_l(
        session, depot_id, product_id, at, exclude_plan_ids=exclude_plan_ids, from_day=from_day
    )
    return view.movable_l + receipts - unloaded


async def _resolved_trips(session: AsyncSession, trip_ids: set[uuid.UUID]) -> dict[uuid.UUID, Trip]:
    """Pour chaque tournée, sa version en vigueur : elle-même si son plan est publié, sinon la tournée de même
    origine dans la version publiée de la lignée (les versions copient les tournées, RM-18)."""
    if not trip_ids:
        return {}
    trips = {
        t.id: t
        for t in (
            await session.execute(select(Trip).where(Trip.id.in_(trip_ids)).options(selectinload(Trip.plan)))
        ).scalars()
    }
    resolved: dict[uuid.UUID, Trip] = {}
    for trip_id, trip in trips.items():
        if trip.plan.status == PlanStatus.PUBLISHED:
            resolved[trip_id] = trip
            continue
        twins = await lineage_twins(session, trip)
        published = [t for t in twins if t.plan.status == PlanStatus.PUBLISHED]
        resolved[trip_id] = published[0] if published else trip
    return resolved


async def _lineage_origins(
    session: AsyncSession, trip: Trip
) -> tuple[list[Plan], Callable[[uuid.UUID], str]]:
    """Versions de la lignée de la tournée et identifiant d'origine de chaque tournée ou arrêt copié."""
    # Import différé : `planning.versions` → `checking` → `mapping` → `availability.service` → ce module.
    from app.planning import versions

    plan = trip.plan if "plan" in trip.__dict__ else await session.get(Plan, trip.plan_id)
    plans = await versions.lineage(session, plan)
    origins = await versions._origins(session, plans)  # correspondances journalisées des versions

    def origin(item: uuid.UUID) -> str:
        return origins.get(str(item), str(item))

    return plans, origin


async def lineage_twins(session: AsyncSession, trip: Trip) -> list[Trip]:
    """Toutes les copies de la tournée dans les versions de sa lignée (elle comprise)."""
    plans, origin = await _lineage_origins(session, trip)
    rows = (
        await session.execute(
            select(Trip).where(Trip.plan_id.in_([p.id for p in plans])).options(selectinload(Trip.plan))
        )
    ).scalars()
    return [t for t in rows if origin(t.id) == origin(trip.id)]


async def _stop_twins(session: AsyncSession, trip: Trip, stop: Stop) -> list[uuid.UUID]:
    """Toutes les copies de l'arrêt dans les versions de la lignée (lui compris)."""
    plans, origin = await _lineage_origins(session, trip)
    rows = await session.execute(
        select(Stop.id).join(Trip, Trip.id == Stop.trip_id).where(Trip.plan_id.in_([p.id for p in plans]))
    )
    return [stop_id for stop_id in rows.scalars() if origin(stop_id) == origin(stop.id)]


async def _keep_decisions(
    session: AsyncSession, at: datetime
) -> list[tuple[uuid.UUID, set[str] | None, datetime]]:
    rows = await session.execute(
        select(Event).where(Event.type == EventType.ON_BOARD_OUTCOME, Event.occurred_at <= at)
    )
    decisions = []
    for event in rows.scalars():
        payload = event.payload or {}
        if payload.get("outcome") != OnBoardOutcome.KEEP.value or not payload.get("truck_id"):
            continue
        compartments = payload.get("compartment_ids")
        decisions.append(
            (uuid.UUID(payload["truck_id"]), set(compartments) if compartments else None, event.occurred_at)
        )
    return decisions


async def _active_trucks(session: AsyncSession) -> set[uuid.UUID]:
    """Camions engagés sur une tournée d'un plan publié (au dépôt, chargée ou en cours)."""
    rows = await session.execute(
        select(Trip.truck_id)
        .join(Plan, Plan.id == Trip.plan_id)
        .where(
            Plan.status == PlanStatus.PUBLISHED,
            Trip.status.in_((TripStatus.AT_DEPOT, TripStatus.LOADED, TripStatus.IN_PROGRESS)),
        )
    )
    return set(rows.scalars())


async def on_board(
    session: AsyncSession, at: datetime, *, truck_id: uuid.UUID | None = None
) -> list[OnBoardLine]:
    """Produit en transit à l'instant `at`, par compartiment (RS-10, RJ-03).

    `unsettled` (RS-10, RS-12) : la tournée qui le porte (version en vigueur) est terminée, le camion n'est
    engagé sur aucune autre tournée, et aucune décision « garder à bord » n'a été prise depuis sa prise en
    charge. Un compartiment portant deux origines donne deux lignes."""
    ledger = await ledger_at(session, at)
    items = [
        (truck, compartment, lot)
        for (truck, compartment), lots in ledger.lots.items()
        for lot in lots
        if lot.volume_l > 0 and (truck_id is None or truck == truck_id)
    ]
    trips = await _resolved_trips(session, {lot.trip_id for _, _, lot in items if lot.trip_id})
    keeps = await _keep_decisions(session, at) if items else []
    active = await _active_trucks(session) if items else set()
    lines = []
    for truck, compartment, lot in items:
        trip = trips.get(lot.trip_id) if lot.trip_id else None
        kept = any(
            k_truck == truck and (k_comps is None or str(compartment) in k_comps) and k_at >= lot.assigned_at
            for k_truck, k_comps, k_at in keeps
        )
        unsettled = (
            trip is not None and trip.status == TripStatus.COMPLETED and truck not in active and not kept
        )
        lines.append(
            OnBoardLine(
                truck_id=truck,
                compartment_id=compartment,
                product_id=lot.product_id,
                origin_depot_id=lot.origin_depot_id,
                volume_l=lot.volume_l,
                since=lot.since,
                trip_id=trip.id if trip is not None else lot.trip_id,
                unsettled=unsettled,
            )
        )
    return lines


async def settle_on_board(
    session: AsyncSession,
    truck_id: uuid.UUID,
    outcome: OnBoardOutcome,
    occurred_at: datetime,
    *,
    compartment_ids: list[uuid.UUID] | None = None,  # None : tout le camion
    depot_id: uuid.UUID | None = None,  # return
    to_truck_id: uuid.UUID | None = None,  # transfer
    to_compartments: dict[uuid.UUID, uuid.UUID] | None = None,  # transfer : compartiment → compartiment
    reason: str | None = None,  # loss
    event_id: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    """Issue du produit à bord (RS-11). `keep` ne crée aucun mouvement et lève l'alerte RS-12 jusqu'à la
    tournée suivante. Renvoie les ids des mouvements créés.

    `keep` est consigné par un événement `on_board_outcome` (payload `outcome`, `truck_id`,
    `compartment_ids`) : celui de `event_id` s'il est fourni (complété au besoin), sinon un nouvel
    événement."""
    outcome = OnBoardOutcome(outcome)
    content = [line for line in await on_board(session, occurred_at, truck_id=truck_id)]
    if compartment_ids is not None:
        wanted = set(compartment_ids)
        content = [line for line in content if line.compartment_id in wanted]
    if not content:
        raise ConflictError("Aucun produit à bord à solder pour ce camion.", code="nothing_on_board")

    if outcome == OnBoardOutcome.KEEP:
        payload = {
            "outcome": OnBoardOutcome.KEEP.value,
            "truck_id": str(truck_id),
            "compartment_ids": [str(c) for c in compartment_ids] if compartment_ids is not None else None,
        }
        event = await session.get(Event, event_id) if event_id else None
        if event is None:
            event = Event(
                day=to_local(occurred_at).date(),
                trip_id=None,
                type=EventType.ON_BOARD_OUTCOME,
                payload=payload,
                occurred_at=occurred_at,
            )
            session.add(event)
        else:
            event.payload = {**payload, **(event.payload or {})}
        await session.flush()
        return []

    by_compartment: dict[uuid.UUID, list[OnBoardLine]] = defaultdict(list)
    for line in content:
        by_compartment[line.compartment_id].append(line)
    movements: list[MovementIn] = []
    for compartment_id, lines in by_compartment.items():
        volume = sum((line.volume_l for line in lines), ZERO)
        base = {
            "product_id": lines[0].product_id,
            "volume_l": volume,
            "occurred_at": occurred_at,
            "truck_id": truck_id,
            "compartment_id": compartment_id,
            "trip_id": lines[0].trip_id,
            "event_id": event_id,
        }
        if outcome == OnBoardOutcome.RETURN:
            if depot_id is None:
                raise ValidationAppError("Retour en cuve : le dépôt de destination est obligatoire.")
            movements.append(MovementIn(kind=StockMovementKind.RETURN, depot_id=depot_id, **base))
        elif outcome == OnBoardOutcome.LOSS:
            if not reason or not reason.strip():
                raise ValidationAppError("Perte : le motif est obligatoire.")
            movements.append(MovementIn(kind=StockMovementKind.LOSS, reason=reason.strip(), **base))
        elif outcome == OnBoardOutcome.TRANSFER:
            target = (to_compartments or {}).get(compartment_id)
            if to_truck_id is None or target is None:
                raise ValidationAppError(
                    "Transbordement : camion et compartiment destinataires obligatoires pour chaque "
                    "compartiment.",
                    details=[{"compartment_id": str(compartment_id)}],
                )
            movements.append(
                MovementIn(
                    kind=StockMovementKind.TRANSFER, to_truck_id=to_truck_id, to_compartment_id=target, **base
                )
            )
    ids = []
    for movement in movements:  # successifs : deux compartiments vers un même destinataire se cumulent
        ids.append(await record_movement(session, movement))
    return ids


async def conservation_gap(session: AsyncSession, product_id: uuid.UUID, at: datetime) -> Decimal:
    """Écart à l'invariant RS-06 (0 attendu). Sert aux tests et à l'enchaîneur de journées."""
    return (await ledger_at(session, at, product_id=product_id)).conservation_gap(product_id)


# ── Appels depuis le chargement et les livraisons (lot L6) ───────────────────


def _loading_time(loading: Loading, trip: Trip) -> datetime:
    return (
        loading.finished_at or loading.started_at or loading.arrived_at or trip.planned_depart_at or utcnow()
    )


async def sync_loading(session: AsyncSession, trip: Trip, loading: Loading) -> list[uuid.UUID]:
    """Un mouvement `loading` par ligne du bon (volume observé, RS-04). Une ressaisie annule et remplace les
    mouvements du bon précédent de la même tournée, quelle que soit sa version (RS-05)."""
    twins = [t.id for t in await lineage_twins(session, trip)]
    previous = (
        (
            await session.execute(
                select(StockMovement.id).where(
                    StockMovement.kind == StockMovementKind.LOADING,
                    StockMovement.status == StockMovementStatus.DONE,
                    StockMovement.trip_id.in_(twins),
                )
            )
        )
        .scalars()
        .all()
    )
    occurred_at = _loading_time(loading, trip)
    new = [
        MovementIn(
            kind=StockMovementKind.LOADING,
            product_id=line.product_id,
            volume_l=line.observed_l,
            occurred_at=occurred_at,
            depot_id=loading.depot_id,
            truck_id=trip.truck_id,
            compartment_id=line.compartment_id,
            trip_id=trip.id,
            loading_line_id=line.id,
            refs={"loading_id": loading.id, "volume_15_l": line.volume_15_l},
        )
        for line in loading.lines
        if line.observed_l > 0
    ]
    rows = await replace_movements(
        session,
        cancel_ids=list(previous),
        new=new,
        reason="Ressaisie du bon de chargement",
        occurred_at=occurred_at,
    )
    return [row.id for row in rows if row.kind == StockMovementKind.LOADING]


async def sync_delivery(session: AsyncSession, trip: Trip, stop: Stop) -> list[uuid.UUID]:
    """Mouvements `delivery` d'un arrêt livré : chaque volume livré est prélevé dans les compartiments du
    camion qui portent ce produit (ordre des positions). Une ressaisie (ou un arrêt sauté) annule et
    remplace les mouvements précédents de l'arrêt (RS-05).

    Un volume livré supérieur au produit à bord n'est jamais refusé (saisie de réalisation, L6-15) : la part
    non couverte n'est pas sortie du transit et est notée dans `refs.uncovered_l` (question V1-4)."""
    stop_ids = await _stop_twins(session, trip, stop)
    previous = (
        (
            await session.execute(
                select(StockMovement).where(
                    StockMovement.kind == StockMovementKind.DELIVERY,
                    StockMovement.status == StockMovementStatus.DONE,
                    StockMovement.refs["stop_id"].astext.in_([str(s) for s in stop_ids]),
                )
            )
        )
        .scalars()
        .all()
    )
    new: list[MovementIn] = []
    if stop.status == StopStatus.DELIVERED:
        occurred_at = stop.actual_arrival_at or stop.actual_departure_at or utcnow()
        cancelled = {m.id for m in previous}
        ledger = replay([m for m in await _movements(session) if m.id not in cancelled], until=occurred_at)
        compartments = {
            c.id: c
            for c in (
                await session.execute(
                    select(TruckCompartment).where(TruckCompartment.truck_id == trip.truck_id)
                )
            ).scalars()
        }
        available = {
            cid: sum((lot.volume_l for lot in ledger.compartment_content(trip.truck_id, cid)), ZERO)
            for cid in compartments
        }
        product_of = {
            cid: (ledger.compartment_content(trip.truck_id, cid) or [None])[0] for cid in compartments
        }
        for delivery in stop.deliveries:
            remaining = _liters(delivery.actual_l or 0)
            for cid in sorted(compartments, key=lambda c: compartments[c].position):
                lot = product_of[cid]
                if (
                    remaining <= 0
                    or lot is None
                    or lot.product_id != delivery.product_id
                    or available[cid] <= 0
                ):
                    continue
                part = min(remaining, available[cid])
                available[cid] -= part
                remaining -= part
                new.append(
                    MovementIn(
                        kind=StockMovementKind.DELIVERY,
                        product_id=delivery.product_id,
                        volume_l=part,
                        occurred_at=occurred_at,
                        truck_id=trip.truck_id,
                        compartment_id=cid,
                        station_id=stop.station_id,
                        trip_id=trip.id,
                        delivery_id=delivery.id,
                        refs={"stop_id": stop.id, "order_id": delivery.order_id},
                    )
                )
            if remaining > 0 and new and new[-1].delivery_id == delivery.id:
                new[-1].refs["uncovered_l"] = str(remaining)
    if not previous and not new:
        return []
    rows = await replace_movements(
        session, cancel_ids=[m.id for m in previous], new=new, reason="Ressaisie de la livraison de l'arrêt"
    )
    return [row.id for row in rows if row.kind == StockMovementKind.DELIVERY]


# ── Alertes (tableau de bord, Journée) ───────────────────────────────────────


async def stock_alerts(session: AsyncSession, day: date) -> list[dict[str, Any]]:
    """Alertes de stock du jour `day` (heure de Douala), au format des alertes du tableau de bord
    (`app/comparison/dashboard.py` : `source`, `severity`, `code`, `message`, `plan_id`, `trip_id`,
    `trip_seq`, `event_id`, `event_type`, `occurred_at`, `payload`) :

    - `stock_variance` : inventaire du jour dont l'écart (RS-02) dépasse `stock_variance_alert_pct` % du
      déplaçable calculé juste avant (tout écart non nul si ce calculé est nul ou négatif) ;
    - `receipt_overdue` : réception prévue non confirmée dont l'heure prévue est passée (maintenant),
      prévue au plus tard le jour `day`.
    """
    threshold = Decimal(str(await get_setting(session, "stock_variance_alert_pct")))
    start, end = local_midnight_utc(day), local_midnight_utc(day + timedelta(days=1))
    labels = await _labels(session)
    alerts: list[dict[str, Any]] = []
    counts = await session.execute(
        select(StockMovement)
        .where(
            StockMovement.kind == StockMovementKind.COUNT,
            StockMovement.status == StockMovementStatus.DONE,
            StockMovement.variance_l.is_not(None),
            StockMovement.occurred_at >= start,
            StockMovement.occurred_at < end,
        )
        .order_by(StockMovement.occurred_at, StockMovement.seq)
    )
    for count in counts.scalars():
        computed = count.volume_l - count.variance_l
        pct = abs(count.variance_l) / computed * 100 if computed > 0 else None
        if count.variance_l == 0 or (pct is not None and pct <= threshold):
            continue
        depot, product = (
            labels["depots"].get(count.depot_id, "?"),
            labels["products"].get(count.product_id, "?"),
        )
        alerts.append(
            _alert(
                "stock_variance",
                f"Écart d'inventaire {product} à {depot} : {'+' if count.variance_l > 0 else ''}"
                f"{_fmt(count.variance_l)} ({'' if pct is None else f'{pct:.1f} %'.replace('.', ',')}"
                f"{'déplaçable calculé nul' if pct is None else ''}).",
                count,
                {
                    "movement_id": str(count.id),
                    "depot_id": str(count.depot_id),
                    "product_id": str(count.product_id),
                    "movable_l": float(count.volume_l),
                    "computed_l": float(computed),
                    "variance_l": float(count.variance_l),
                    "variance_pct": None if pct is None else float(round(pct, 2)),
                    "threshold_pct": float(threshold),
                },
            )
        )
    now = utcnow()
    for receipt in sorted(await _planned_receipts(session), key=lambda r: r.occurred_at):
        if receipt.occurred_at >= now or receipt.occurred_at >= end:
            continue
        depot, product = (
            labels["depots"].get(receipt.depot_id, "?"),
            labels["products"].get(receipt.product_id, "?"),
        )
        alerts.append(
            _alert(
                "receipt_overdue",
                f"Réception {product} attendue à {depot} le {format_local_dm_hm(receipt.occurred_at)} "
                f"({_fmt(receipt.volume_l)}) non confirmée.",
                receipt,
                {
                    "movement_id": str(receipt.id),
                    "depot_id": str(receipt.depot_id),
                    "product_id": str(receipt.product_id),
                    "volume_l": float(receipt.volume_l),
                    "expected_at": receipt.occurred_at.isoformat(),
                },
            )
        )
    return alerts


def format_local_dm_hm(moment: datetime) -> str:
    return to_local(moment).strftime("%d/%m à %H:%M")


def _alert(code: str, message: str, movement: StockMovement, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": "stock",
        "severity": Severity.WARNING,
        "code": code,
        "message": message,
        "plan_id": None,
        "trip_id": None,
        "trip_seq": None,
        "event_id": None,
        "event_type": None,
        "occurred_at": movement.occurred_at,
        "payload": payload,
    }


async def _labels(session: AsyncSession) -> dict[str, dict[uuid.UUID, str]]:
    return {
        "depots": dict((await session.execute(select(Depot.id, Depot.code))).all()),
        "products": dict((await session.execute(select(Product.id, Product.code))).all()),
    }
