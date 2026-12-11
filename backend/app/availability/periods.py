"""Indisponibilités avec début et fin (RJ-02, lot V5) : modèle, fonctions et API.

Une période rend un camion ou un chauffeur indisponible de `starts_at` à `ends_at` (exclue), ou sans
fin connue (`ends_at` nul : période ouverte). Panne (RP-06), maintenance, congé passent par là.

Fonctions réutilisables (session de l'appelant, `flush`, jamais de `commit`)
----------------------------------------------------------------------------
    await open_period(session, resource, resource_id, start, reason, event_id=None, *, kind=…, end=None)
        Ouvre une période (fin ouverte par défaut). Idempotente : si une période ouverte du même
        camion ou chauffeur couvre déjà `start`, elle est renvoyée telle quelle. Chevauchement avec une
        autre période → `ConflictError` (409 `period_overlap`).
    await close_period(session, resource, resource_id, end)
        Clôt la période ouverte de la ressource (remise en service RP-06). `NotFoundError` s'il n'y en a pas.
    await set_period_end(session, period_id, end)          # fixe, déplace ou retire la fin
    await list_periods(session, resource=None, resource_id=None, start=None, end=None)
    await periods_covering_day(session, day, tz_name)     # {(resource, id): période} pour le jour J

Règle de combinaison avec les saisies du jour (F2.2, F2.3)
-----------------------------------------------------------
Pour un jour J (journée locale Africa/Douala, de minuit à minuit) :

1. une **saisie du jour** (`daily_resource_status`) fait foi pour ce jour, qu'elle dise disponible ou
   indisponible : elle l'emporte sur toute période ;
2. sinon, une période qui **recouvre une partie de la journée J** (début avant la fin de J, fin absente
   ou après le début de J) rend la ressource indisponible pour J, avec le motif de la période ;
3. sinon la ressource est disponible pour J (sous réserve du référentiel, RM-03 / RM-04).

Une remise en service à 15 h laisse donc la journée entière indisponible (valeur par défaut prudente,
question V5-1) : le dispatcher peut la rendre disponible par une saisie du jour.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.core.deps import CurrentUser, Page, PageDep, SessionDep, require_roles
from app.core.enums import Role, UnavailabilityKind, enum_col
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.core.settings_store import get_setting
from app.core.time import DEFAULT_TZ, local_midnight_utc, to_local
from app.orders.schemas import UtcDatetime
from app.referentials.models import Driver, Truck

Resource = Literal["truck", "driver"]

KIND_FR = {
    UnavailabilityKind.BREAKDOWN: "Panne",
    UnavailabilityKind.MAINTENANCE: "Maintenance",
    UnavailabilityKind.LEAVE: "Congé",
    UnavailabilityKind.OTHER: "Indisponible",
}


# --- Modèle ----------------------------------------------------------------------------------


class UnavailabilityPeriod(Base, IdMixin, TimestampMixin):
    """Indisponibilité d'un camion OU d'un chauffeur, de `starts_at` à `ends_at` (exclue, nulle =
    ouverte). Migration `v5_periodes`."""

    __tablename__ = "unavailability_periods"
    __table_args__ = (
        CheckConstraint("(truck_id IS NULL) <> (driver_id IS NULL)", name="ck_period_one_resource"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_period_bounds"),
        Index("ix_unavailability_periods_truck", "truck_id", "starts_at"),
        Index("ix_unavailability_periods_driver", "driver_id", "starts_at"),
    )

    truck_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("trucks.id"))
    driver_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("drivers.id"))
    kind: Mapped[UnavailabilityKind] = mapped_column(
        enum_col(UnavailabilityKind), default=UnavailabilityKind.OTHER
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)
    event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"))

    @property
    def resource(self) -> Resource:
        return "truck" if self.truck_id is not None else "driver"

    @property
    def resource_id(self) -> uuid.UUID:
        return self.truck_id if self.truck_id is not None else self.driver_id

    def covers(self, moment: datetime) -> bool:
        return self.starts_at <= moment and (self.ends_at is None or moment < self.ends_at)


# --- Fonctions -------------------------------------------------------------------------------


def _column(resource: Resource):
    if resource == "truck":
        return UnavailabilityPeriod.truck_id
    if resource == "driver":
        return UnavailabilityPeriod.driver_id
    raise ValidationAppError(
        f"Ressource inconnue : « {resource} » (attendu : truck ou driver).",
        details=[{"field": "resource", "message": "Attendu : truck ou driver."}],
    )


def _aware(moment: datetime, field: str) -> datetime:
    if moment.tzinfo is None:
        raise ValidationAppError(
            "Horodatage sans fuseau : toutes les heures doivent être en UTC (RM-20).",
            details=[{"field": field, "message": "Fuseau horaire manquant."}],
        )
    return moment


def overlap_condition(start: datetime | None, end: datetime | None):
    """Condition SQL : la période recouvre [start, end[ (bornes nulles = infinies)."""
    conditions = []
    if end is not None:
        conditions.append(UnavailabilityPeriod.starts_at < end)
    if start is not None:
        conditions.append(or_(UnavailabilityPeriod.ends_at.is_(None), UnavailabilityPeriod.ends_at > start))
    return conditions


async def _resource_label(session: AsyncSession, resource: Resource, resource_id: uuid.UUID) -> str:
    if resource == "truck":
        truck = await session.get(Truck, resource_id)
        if truck is None or truck.deleted_at is not None:
            raise NotFoundError("Camion introuvable.", details=[{"truck_id": str(resource_id)}])
        return truck.plate
    driver = await session.get(Driver, resource_id)
    if driver is None or driver.deleted_at is not None:
        raise NotFoundError("Chauffeur introuvable.", details=[{"driver_id": str(resource_id)}])
    return driver.full_name


async def _overlapping(
    session: AsyncSession,
    resource: Resource,
    resource_id: uuid.UUID,
    start: datetime,
    end: datetime | None,
    *,
    exclude_id: uuid.UUID | None = None,
) -> list[UnavailabilityPeriod]:
    stmt = select(UnavailabilityPeriod).where(
        _column(resource) == resource_id, *overlap_condition(start, end)
    )
    if exclude_id is not None:
        stmt = stmt.where(UnavailabilityPeriod.id != exclude_id)
    return list((await session.execute(stmt.order_by(UnavailabilityPeriod.starts_at))).scalars())


def _overlap_error(label: str, other: UnavailabilityPeriod) -> ConflictError:
    until = f"au {to_local(other.ends_at):%d/%m/%Y %H:%M}" if other.ends_at else "sans fin connue"
    return ConflictError(
        f"{label} a déjà une indisponibilité sur cette période "
        f"(du {to_local(other.starts_at):%d/%m/%Y %H:%M} {until}).",
        code="period_overlap",
        details=[{"period_id": str(other.id)}],
    )


async def open_period(
    session: AsyncSession,
    resource: Resource,
    resource_id: uuid.UUID,
    start: datetime,
    reason: str | None,
    event_id: uuid.UUID | None = None,
    *,
    kind: UnavailabilityKind | None = None,
    end: datetime | None = None,
) -> UnavailabilityPeriod:
    """Ouvre une indisponibilité de `start` à `end` (nulle = sans fin connue).

    Idempotente pour une période ouverte : si une période sans fin de la ressource couvre déjà `start`
    (ex. deuxième déclaration de la même panne), elle est renvoyée sans modification. Tout autre
    chevauchement lève `ConflictError` (409 `period_overlap`). Par défaut, `kind` vaut `breakdown`
    quand un événement est fourni (panne RP-06), `other` sinon."""
    _aware(start, "starts_at")
    if end is not None and _aware(end, "ends_at") <= start:
        raise ValidationAppError(
            "La fin de l'indisponibilité doit suivre son début.",
            details=[{"field": "ends_at", "message": "Fin antérieure ou égale au début."}],
        )
    label = await _resource_label(session, resource, resource_id)
    others = await _overlapping(session, resource, resource_id, start, end)
    if others:
        current = others[0]
        if end is None and current.ends_at is None and current.covers(start):
            return current
        raise _overlap_error(label, current)
    if kind is None:
        kind = UnavailabilityKind.BREAKDOWN if event_id is not None else UnavailabilityKind.OTHER
    period = UnavailabilityPeriod(
        truck_id=resource_id if resource == "truck" else None,
        driver_id=resource_id if resource == "driver" else None,
        kind=kind,
        starts_at=start,
        ends_at=end,
        reason=(reason or "").strip() or None,
        event_id=event_id,
    )
    session.add(period)
    await session.flush()
    return period


async def close_period(
    session: AsyncSession, resource: Resource, resource_id: uuid.UUID, end: datetime
) -> UnavailabilityPeriod:
    """Clôt à `end` la période ouverte (sans fin) de la ressource commencée avant `end` — remise en
    service (RP-06). `NotFoundError` (404 `no_open_period`) s'il n'y en a pas."""
    _aware(end, "ends_at")
    label = await _resource_label(session, resource, resource_id)
    period = (
        await session.execute(
            select(UnavailabilityPeriod)
            .where(
                _column(resource) == resource_id,
                UnavailabilityPeriod.ends_at.is_(None),
                UnavailabilityPeriod.starts_at < end,
            )
            .order_by(UnavailabilityPeriod.starts_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if period is None:
        raise NotFoundError(
            f"{label} n'a pas d'indisponibilité en cours à clore avant cette heure.",
            code="no_open_period",
            details=[{f"{resource}_id": str(resource_id), "ends_at": end.isoformat()}],
        )
    period.ends_at = end
    await session.flush()
    return period


async def set_period_end(
    session: AsyncSession, period_id: uuid.UUID, end: datetime | None
) -> UnavailabilityPeriod:
    """Fixe, déplace ou retire (`None`) la fin d'une période, sans chevaucher une autre période."""
    period = await session.get(UnavailabilityPeriod, period_id)
    if period is None:
        raise NotFoundError("Période d'indisponibilité introuvable.")
    if end is not None and _aware(end, "ends_at") <= period.starts_at:
        raise ValidationAppError(
            "La fin de l'indisponibilité doit suivre son début.",
            details=[{"field": "ends_at", "message": "Fin antérieure ou égale au début."}],
        )
    others = await _overlapping(
        session, period.resource, period.resource_id, period.starts_at, end, exclude_id=period.id
    )
    if others:
        raise _overlap_error(await _resource_label(session, period.resource, period.resource_id), others[0])
    period.ends_at = end
    await session.flush()
    return period


async def list_periods(
    session: AsyncSession,
    *,
    resource: Resource | None = None,
    resource_id: uuid.UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[UnavailabilityPeriod]:
    """Périodes qui recouvrent [start, end[ (bornes facultatives), par début croissant."""
    stmt = select(UnavailabilityPeriod).where(*overlap_condition(start, end))
    if resource is not None:
        column = _column(resource)
        stmt = stmt.where(column.is_not(None) if resource_id is None else column == resource_id)
    elif resource_id is not None:
        stmt = stmt.where(
            or_(UnavailabilityPeriod.truck_id == resource_id, UnavailabilityPeriod.driver_id == resource_id)
        )
    stmt = stmt.order_by(UnavailabilityPeriod.starts_at, UnavailabilityPeriod.id)
    return list((await session.execute(stmt)).scalars())


def day_bounds(day: date, tz_name: str = DEFAULT_TZ) -> tuple[datetime, datetime]:
    """Journée locale J en UTC : [minuit J, minuit J+1[."""
    return local_midnight_utc(day, tz_name), local_midnight_utc(day + timedelta(days=1), tz_name)


async def periods_covering_day(
    session: AsyncSession, day: date, tz_name: str | None = None
) -> dict[tuple[Resource, uuid.UUID], UnavailabilityPeriod]:
    """Période qui rend chaque ressource indisponible pour le jour J (règle 2 de l'en-tête). Si
    plusieurs périodes recouvrent la journée, la plus récemment commencée est retenue (son motif)."""
    tz_name = tz_name or await get_setting(session, "timezone") or DEFAULT_TZ
    start, end = day_bounds(day, tz_name)
    found: dict[tuple[Resource, uuid.UUID], UnavailabilityPeriod] = {}
    for period in await list_periods(session, start=start, end=end):
        found[(period.resource, period.resource_id)] = period  # tri par début croissant
    return found


@dataclass(slots=True, frozen=True)
class DayStatus:
    """Statut d'une ressource pour un jour, après combinaison (voir l'en-tête du module)."""

    available: bool
    reason: str | None
    source: Literal["daily", "period"] | None  # d'où vient le statut ; None = rien de saisi
    period: UnavailabilityPeriod | None = None


def period_reason(period: UnavailabilityPeriod) -> str:
    """Motif affiché pour un jour couvert par une période : « Panne : moteur (jusqu'au 14/01 15:00) »."""
    text = KIND_FR.get(UnavailabilityKind(period.kind), "Indisponible")
    if period.reason:
        text = f"{text} : {period.reason}"
    until = f"jusqu'au {to_local(period.ends_at):%d/%m/%Y %H:%M}" if period.ends_at else "sans fin connue"
    return f"{text} ({until})"


def combine_day_status(
    daily_available: bool | None, daily_reason: str | None, period: UnavailabilityPeriod | None
) -> DayStatus:
    """Règle de combinaison RJ-02 (pure) : saisie du jour, sinon période, sinon disponible.

    `daily_available` : valeur de la saisie du jour (`None` = pas de saisie)."""
    if daily_available is not None:
        return DayStatus(
            available=daily_available,
            reason=None if daily_available else daily_reason,
            source="daily",
            period=period,
        )
    if period is not None:
        return DayStatus(available=False, reason=period_reason(period), source="period", period=period)
    return DayStatus(available=True, reason=None, source=None)


# --- API (montée par `app/availability/router.py`) -------------------------------------------


class PeriodIn(BaseModel):
    resource: Resource
    resource_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime | None = Field(default=None, description="Fin (exclue) ; `null` = sans fin connue")
    kind: UnavailabilityKind = UnavailabilityKind.OTHER
    reason: str | None = None

    @model_validator(mode="after")
    def _bounds(self):
        if self.ends_at is not None and self.ends_at <= self.starts_at:
            raise ValueError("La fin de l'indisponibilité doit suivre son début.")
        return self


class PeriodPatch(BaseModel):
    """Fin de la période : horodatage, ou `null` pour la rouvrir (sans fin connue)."""

    ends_at: datetime | None
    reason: str | None = None


class PeriodOut(BaseModel):
    id: uuid.UUID
    resource: Resource
    resource_id: uuid.UUID
    truck_id: uuid.UUID | None
    driver_id: uuid.UUID | None
    label: str  # immatriculation du camion ou nom du chauffeur
    kind: UnavailabilityKind
    kind_label: str
    reason: str | None
    starts_at: UtcDatetime
    ends_at: UtcDatetime | None
    open: bool  # sans fin connue
    event_id: uuid.UUID | None
    created_at: UtcDatetime
    created_by: uuid.UUID | None


async def _labels(session: AsyncSession, periods: list[UnavailabilityPeriod]) -> dict[uuid.UUID, str]:
    truck_ids = {p.truck_id for p in periods if p.truck_id}
    driver_ids = {p.driver_id for p in periods if p.driver_id}
    labels: dict[uuid.UUID, str] = {}
    if truck_ids:
        labels.update(
            (await session.execute(select(Truck.id, Truck.plate).where(Truck.id.in_(truck_ids)))).all()
        )
    if driver_ids:
        labels.update(
            (
                await session.execute(select(Driver.id, Driver.full_name).where(Driver.id.in_(driver_ids)))
            ).all()
        )
    return labels


def period_out(period: UnavailabilityPeriod, label: str) -> PeriodOut:
    kind = UnavailabilityKind(period.kind)
    return PeriodOut(
        id=period.id,
        resource=period.resource,
        resource_id=period.resource_id,
        truck_id=period.truck_id,
        driver_id=period.driver_id,
        label=label,
        kind=kind,
        kind_label=KIND_FR[kind],
        reason=period.reason,
        starts_at=period.starts_at,
        ends_at=period.ends_at,
        open=period.ends_at is None,
        event_id=period.event_id,
        created_at=period.created_at,
        created_by=period.created_by,
    )


async def _out(session: AsyncSession, period: UnavailabilityPeriod) -> PeriodOut:
    await session.refresh(period)
    return period_out(period, (await _labels(session, [period]))[period.resource_id])


periods_router = APIRouter(tags=["disponibilité du jour"])
Dispatcher = Depends(require_roles(Role.DISPATCHER))


@periods_router.get("/availability/periods", response_model=Page[PeriodOut])
async def get_periods(
    session: SessionDep,
    _: CurrentUser,
    page: PageDep,
    resource: Resource | None = None,
    id: uuid.UUID | None = Query(default=None, description="Identifiant du camion ou du chauffeur"),  # noqa: A002
    from_: date | None = Query(default=None, alias="from", description="Premier jour (inclus)"),
    to: date | None = Query(default=None, description="Dernier jour (inclus)"),
) -> Page[PeriodOut]:
    """Indisponibilités qui recouvrent les jours `from` à `to` (journées locales), filtrables par
    ressource ; par début croissant."""
    if from_ and to and to < from_:
        raise ValidationAppError(
            "Le dernier jour précède le premier.", details=[{"field": "to", "message": "Avant `from`."}]
        )
    tz_name = await get_setting(session, "timezone") or DEFAULT_TZ
    start = day_bounds(from_, tz_name)[0] if from_ else None
    end = day_bounds(to, tz_name)[1] if to else None
    periods = await list_periods(session, resource=resource, resource_id=id, start=start, end=end)
    chunk = periods[page.offset : page.offset + page.limit]
    labels = await _labels(session, chunk)
    return Page[PeriodOut](
        items=[period_out(p, labels.get(p.resource_id, "")) for p in chunk],
        total=len(periods),
        limit=page.limit,
        offset=page.offset,
    )


@periods_router.post(
    "/availability/periods", response_model=PeriodOut, status_code=201, dependencies=[Dispatcher]
)
async def post_period(payload: PeriodIn, session: SessionDep) -> PeriodOut:
    """Déclare une indisponibilité (maintenance, congé…) ; `ends_at` nul = sans fin connue.
    409 `period_overlap` si elle chevauche une autre indisponibilité de la même ressource."""
    label = await _resource_label(session, payload.resource, payload.resource_id)
    others = await _overlapping(
        session, payload.resource, payload.resource_id, payload.starts_at, payload.ends_at
    )
    if others:
        raise _overlap_error(label, others[0])
    period = await open_period(
        session,
        payload.resource,
        payload.resource_id,
        payload.starts_at,
        payload.reason,
        kind=payload.kind,
        end=payload.ends_at,
    )
    return await _out(session, period)


@periods_router.patch(
    "/availability/periods/{period_id}", response_model=PeriodOut, dependencies=[Dispatcher]
)
async def patch_period(period_id: uuid.UUID, payload: PeriodPatch, session: SessionDep) -> PeriodOut:
    """Fixe la fin d'une indisponibilité (retour anticipé, prolongation) ou la rouvre (`ends_at: null`)."""
    period = await set_period_end(session, period_id, payload.ends_at)
    if "reason" in payload.model_fields_set:
        period.reason = (payload.reason or "").strip() or None
        await session.flush()
    return await _out(session, period)
