"""Disponibilité du jour (F2) : stocks dépôt, affectabilité des camions et des chauffeurs,
affectation chauffeur ↔ camion.

Fonctions réutilisables par les autres lots (lecture seule, aucune ne valide la transaction)
-------------------------------------------------------------------------------------------
    await load_day_resources(session, day) -> DayResources
        Tous les camions et chauffeurs du référentiel avec, pour le jour J : marquage du jour,
        motif de blocage (RM-04 via `truck_block_reason`, RM-03 via `driver_block_reason` /
        `driver_unavailable_reason`) et affectation chauffeur ↔ camion effective.
        `DayResources.trucks` / `.drivers` : listes de `TruckDay` / `DriverDay` ;
        `.assignments` : {driver_id: truck_id}.
        Le statut du jour combine les saisies du jour et les périodes d'indisponibilité (RJ-02, lot V5,
        règle dans `app/availability/periods.py`) : la saisie du jour l'emporte, sinon une période
        qui recouvre la journée rend la ressource indisponible.
    await current_depot_stocks(session, day) -> {(depot_id, product_id): DailyDepotStock}
        Saisie qui fait foi (la plus récente) pour chaque couple renseigné ; couple absent =
        stock non renseigné (RM-08 : avertissement). Une saisie effacée compte comme absente.
    await record_depot_stock(session, depot_id=…, product_id=…, day=…, available_l=…, user_id=…,
                             occurred_at=None)
        Nouvelle saisie de stock (ex. pénurie F6.3) : ajoute une ligne, n'écrase jamais, et enregistre
        l'inventaire correspondant au registre des mouvements (addendum V2, RS-01).
    await registry_depot_stocks(session, day) -> {(depot_id, product_id): DepotStockView}
        Trois stocks du registre (déplaçable, en transit, réel) à la fin du jour J.

Addendum V2 : le registre des mouvements (`app/stock`) est la source de vérité du stock ; les saisies de
`daily_depot_stocks` restent écrites et lisibles pour compatibilité. Une saisie n'est jamais refusée parce
qu'elle est inférieure au produit déjà chargé (RS-08).

Affectation effective du jour (F2.4) : une ligne `daily_truck_drivers` fait foi ; sans ligne, le
chauffeur reprend son camion habituel (`drivers.default_truck_id`) si aucun autre chauffeur ne l'a
pris pour la journée. Un camion a au plus un chauffeur par jour, et inversement.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.availability import periods as availability_periods
from app.availability.models import DailyDepotStock, DailyResourceStatus, DailyTruckDriver
from app.core.time import local_midnight_utc, utcnow
from app.planning.domain import DriverD, TruckD
from app.planning.violations.eligibility import (
    driver_block_reason,
    driver_unavailable_reason,
    truck_block_reason,
)
from app.referentials.models import Carrier, Driver, Truck
from app.stock import service as stock_service

# --- Camions et chauffeurs -------------------------------------------------------------------


@dataclass(slots=True)
class TruckDay:
    truck: Truck
    carrier_name: str | None
    available_today: bool
    day_reason: str | None
    block_reason: str | None  # RM-04 ; None = affectable
    driver: Driver | None = None
    assignment_source: str | None = None  # "daily" | "default"
    # RJ-02 : origine du statut du jour ("daily" saisie du jour, "period" période) et période en cours.
    day_source: str | None = None
    period: "availability_periods.UnavailabilityPeriod | None" = None

    @property
    def assignable(self) -> bool:
        return self.block_reason is None


@dataclass(slots=True)
class DriverDay:
    driver: Driver
    carrier_name: str | None
    available_today: bool
    day_reason: str | None
    block_reason: str | None  # None = affectable
    rm03_reason: str | None  # motif RM-03 (permis, habilitation) s'il y en a un
    default_truck: Truck | None = None
    truck: Truck | None = None
    assignment_source: str | None = None  # "daily" | "default"
    day_source: str | None = None  # RJ-02, voir TruckDay
    period: "availability_periods.UnavailabilityPeriod | None" = None

    @property
    def assignable(self) -> bool:
        return self.block_reason is None


@dataclass(slots=True)
class DayResources:
    day: date
    trucks: list[TruckDay]
    drivers: list[DriverDay]

    @property
    def assignments(self) -> dict[uuid.UUID, uuid.UUID]:
        """Affectation effective du jour : {driver_id: truck_id}."""
        return {d.driver.id: d.truck.id for d in self.drivers if d.truck is not None}


def truck_domain(truck: Truck, available_today: bool = True) -> TruckD:
    """Vue minimale d'un camion pour `truck_block_reason` (RM-04)."""
    return TruckD(
        id=str(truck.id),
        plate=truck.plate,
        size=truck.size,
        compartments=(),
        carrier_id=str(truck.carrier_id) if truck.carrier_id else None,
        status=truck.status,
        available_today=available_today,
    )


def driver_domain(driver: Driver, available_today: bool = True) -> DriverD:
    """Vue minimale d'un chauffeur pour `driver_block_reason` (RM-03)."""
    return DriverD(
        id=str(driver.id),
        full_name=driver.full_name,
        carrier_id=str(driver.carrier_id) if driver.carrier_id else None,
        license_expiry=driver.license_expiry,
        hazmat_cert=driver.hazmat_cert,
        hazmat_expiry=driver.hazmat_expiry,
        status=driver.status.value,
        available_today=available_today,
        default_truck_id=str(driver.default_truck_id) if driver.default_truck_id else None,
    )


async def load_day_resources(session: AsyncSession, day: date) -> DayResources:
    trucks = (
        (
            await session.execute(
                select(Truck).where(Truck.deleted_at.is_(None)).order_by(Truck.plate, Truck.id)
            )
        )
        .scalars()
        .all()
    )
    drivers = (
        (
            await session.execute(
                select(Driver).where(Driver.deleted_at.is_(None)).order_by(Driver.full_name, Driver.id)
            )
        )
        .scalars()
        .all()
    )
    carriers = dict((await session.execute(select(Carrier.id, Carrier.name))).all())
    marks = (
        (await session.execute(select(DailyResourceStatus).where(DailyResourceStatus.day == day)))
        .scalars()
        .all()
    )
    covering = await availability_periods.periods_covering_day(session, day)
    truck_marks = {m.truck_id: m for m in marks if m.truck_id is not None}
    driver_marks = {m.driver_id: m for m in marks if m.driver_id is not None}
    daily = (
        (await session.execute(select(DailyTruckDriver).where(DailyTruckDriver.day == day))).scalars().all()
    )

    truck_days: dict[uuid.UUID, TruckDay] = {}
    for truck in trucks:
        mark = truck_marks.get(truck.id)
        status = availability_periods.combine_day_status(
            mark.available if mark else None, mark.reason if mark else None, covering.get(("truck", truck.id))
        )
        truck_days[truck.id] = TruckDay(
            truck=truck,
            carrier_name=carriers.get(truck.carrier_id),
            available_today=status.available,
            day_reason=status.reason,
            block_reason=truck_block_reason(truck_domain(truck, status.available)),
            day_source=status.source,
            period=status.period,
        )

    driver_days: dict[uuid.UUID, DriverDay] = {}
    for driver in drivers:
        mark = driver_marks.get(driver.id)
        status = availability_periods.combine_day_status(
            mark.available if mark else None,
            mark.reason if mark else None,
            covering.get(("driver", driver.id)),
        )
        domain = driver_domain(driver, status.available)
        default_truck = truck_days.get(driver.default_truck_id)
        driver_days[driver.id] = DriverDay(
            driver=driver,
            carrier_name=carriers.get(driver.carrier_id),
            available_today=status.available,
            day_reason=status.reason,
            block_reason=driver_unavailable_reason(domain, day),
            rm03_reason=driver_block_reason(domain, day),
            default_truck=default_truck.truck if default_truck else None,
            day_source=status.source,
            period=status.period,
        )

    def _link(driver_day: DriverDay, truck_day: TruckDay, source: str) -> None:
        driver_day.truck, driver_day.assignment_source = truck_day.truck, source
        truck_day.driver, truck_day.assignment_source = driver_day.driver, source

    # 1. Les affectations du jour font foi.
    for row in daily:
        if row.driver_id in driver_days and row.truck_id in truck_days:
            _link(driver_days[row.driver_id], truck_days[row.truck_id], "daily")
    # 2. Sinon le camion habituel, s'il est encore libre ; les chauffeurs affectables sont servis d'abord.
    pending = [d for d in driver_days.values() if d.truck is None and d.default_truck is not None]
    for driver_day in sorted(pending, key=lambda d: not d.assignable):
        truck_day = truck_days[driver_day.default_truck.id]
        if truck_day.driver is None:
            _link(driver_day, truck_day, "default")

    return DayResources(day=day, trucks=list(truck_days.values()), drivers=list(driver_days.values()))


# --- Stocks dépôt ----------------------------------------------------------------------------


async def latest_depot_stock_entries(
    session: AsyncSession, day: date
) -> dict[tuple[uuid.UUID, uuid.UUID], DailyDepotStock]:
    """Dernière saisie de chaque (dépôt, produit) du jour J, effacements compris (`available_l` nul)."""
    rows = (
        (
            await session.execute(
                select(DailyDepotStock)
                .where(DailyDepotStock.day == day)
                .order_by(DailyDepotStock.entered_at, DailyDepotStock.id)
            )
        )
        .scalars()
        .all()
    )
    # Parcours chronologique : la dernière saisie de chaque couple remplace les précédentes.
    return {(row.depot_id, row.product_id): row for row in rows}


async def current_depot_stocks(
    session: AsyncSession, day: date
) -> dict[tuple[uuid.UUID, uuid.UUID], DailyDepotStock]:
    """Saisie qui fait foi (la plus récente) pour chaque (dépôt, produit) renseigné le jour J.

    Un couple jamais saisi, ou dont la dernière saisie a été effacée, est absent du résultat
    (stock non renseigné, RM-08) : `available_l` n'est donc jamais nul ici."""
    latest = await latest_depot_stock_entries(session, day)
    return {key: row for key, row in latest.items() if row.available_l is not None}


async def depot_stock_counts(session: AsyncSession, day: date) -> dict[tuple[uuid.UUID, uuid.UUID], int]:
    """Nombre de saisies conservées par (dépôt, produit) pour le jour J."""
    rows = await session.execute(
        select(DailyDepotStock.depot_id, DailyDepotStock.product_id, func.count())
        .where(DailyDepotStock.day == day)
        .group_by(DailyDepotStock.depot_id, DailyDepotStock.product_id)
    )
    return {(depot_id, product_id): count for depot_id, product_id, count in rows}


async def record_depot_stock(
    session: AsyncSession,
    *,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    day: date,
    available_l: Decimal | float | None,
    user_id: uuid.UUID | None,
    occurred_at: datetime | None = None,
) -> DailyDepotStock:
    """Ajoute une saisie de stock (F2.1). Les saisies précédentes sont conservées ; la plus
    récente fait foi. `available_l=None` efface la saisie : le stock redevient « non renseigné ».

    Addendum V2 : une valeur saisie est aussi un inventaire du déplaçable au registre (RS-01), constaté à
    `occurred_at` (défaut : l'heure de saisie). Un effacement n'a pas d'équivalent au registre (V1-1)."""
    entered_at = utcnow()
    entry = DailyDepotStock(
        depot_id=depot_id,
        product_id=product_id,
        day=day,
        available_l=None if available_l is None else Decimal(str(available_l)),
        entered_at=entered_at,
        entered_by=user_id,
    )
    session.add(entry)
    await session.flush()
    if entry.available_l is not None:
        await stock_service.record_count(
            session, depot_id, product_id, entry.available_l, occurred_at or entered_at
        )
    return entry


def end_of_day(day: date) -> datetime:
    """Dernier instant du jour J (heure de Douala), en UTC."""
    return local_midnight_utc(day + timedelta(days=1)) - timedelta(microseconds=1)


async def registry_depot_stocks(
    session: AsyncSession, day: date
) -> dict[tuple[uuid.UUID, uuid.UUID], "stock_service.DepotStockView"]:
    """Trois stocks du registre (addendum V2) par (dépôt, produit), à la fin du jour J."""
    views = await stock_service.depot_stocks(session, end_of_day(day))
    return {(view.depot_id, view.product_id): view for view in views}
