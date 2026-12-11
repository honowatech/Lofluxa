"""Contrat du module de stock (addendum V2). Lot V1 propriétaire.

Gabarits : chaque fonction lève `NotImplementedError` tant que le lot V1 n'a pas livré. Les autres lots
consomment ces signatures et les simulent dans leurs tests (monkeypatch), voir `docs/CONTRATS.md` §9.
Unité : litres observés (RS-04). Heures : `datetime` avec fuseau, UTC (RM-20).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import OnBoardOutcome, StockMovementKind, StockMovementStatus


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


async def record_movement(session: AsyncSession, movement: MovementIn) -> uuid.UUID:
    """Enregistre un mouvement (contrôles : volume > 0, produit et compartiment compatibles, transit suffisant
    pour delivery / return / transfer / loss). Lève `RuleViolationError` sinon. Renvoie l'id du mouvement."""
    raise NotImplementedError


async def record_count(
    session: AsyncSession,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    movable_l: Decimal,
    occurred_at: datetime,
) -> tuple[uuid.UUID, Decimal | None]:
    """Inventaire du déplaçable (RS-01). Renvoie (id du mouvement, écart d'inventaire RS-02 ou None)."""
    raise NotImplementedError


async def depot_stock(
    session: AsyncSession, depot_id: uuid.UUID, product_id: uuid.UUID, at: datetime
) -> DepotStockView:
    """Stocks constatés à l'instant `at` (réceptions prévues exclues du déplaçable)."""
    raise NotImplementedError


async def depot_stocks(session: AsyncSession, at: datetime) -> list[DepotStockView]:
    """Tous les (dépôt, produit) ayant au moins un mouvement, à l'instant `at`."""
    raise NotImplementedError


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
    (RS-09)."""
    raise NotImplementedError


async def on_board(
    session: AsyncSession, at: datetime, *, truck_id: uuid.UUID | None = None
) -> list[OnBoardLine]:
    """Produit en transit à l'instant `at`, par compartiment (RS-10, RJ-03)."""
    raise NotImplementedError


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
    tournée suivante. Renvoie les ids des mouvements créés."""
    raise NotImplementedError


async def conservation_gap(session: AsyncSession, product_id: uuid.UUID, at: datetime) -> Decimal:
    """Écart à l'invariant RS-06 (0 attendu). Sert aux tests et à l'enchaîneur de journées."""
    raise NotImplementedError
