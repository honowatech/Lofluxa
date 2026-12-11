"""Produit indisponible au dépôt (F6.3, alerte de pénurie RS-08) — lots L10 puis V2.

Déroulé : Supply saisit le stock (`declare`) → le système l'enregistre comme **inventaire du stock
déplaçable** (RS-01), signale les tournées impactées et leurs options → le dispatcher décide tournée par
tournée (`resolve`) : réduire les volumes, reporter des commandes (`postponed`) ou changer de dépôt.
Chaque décision modifie une nouvelle version du plan (RM-18), recontrôlée par les règles (RM-08 comprise).

Calcul (addendum V2, `docs/SPEC_V2_Stock_Temps.md` §3) — le même que RM-08 V2 :
  - `new_available_l` est le stock **déplaçable** constaté : il ne compte jamais le produit déjà chargé
    (en transit, y compris dans un camion en panne). Une saisie n'est donc jamais refusée parce qu'elle
    est inférieure à ce qui est déjà chargé (l'ancien refus `stock_below_loaded` est supprimé) ;
  - les tournées pas encore chargées (`rules.depot_pending_volumes`) sont prises dans l'ordre de leur
    heure d'arrivée au dépôt ; chacune dispose du **déplaçable projeté** à cette heure
    (`stock.projected_movable`, RS-07 : réceptions prévues avant cette heure comprises, chargements des
    autres plans publiés déduits) diminué de ce que les tournées précédentes ont pris
    (`rules.depot_stock_coverage`) ; celles qu'il ne couvre plus en entier sont « impactées ».
`loaded_l` (volume des tournées du jour déjà chargées à ce dépôt) n'est plus qu'une information.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.availability import service as availability_service
from app.core.enums import EventType, PlanKind, PlanStatus, StopStatus, TripStatus, UnservedReason
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.core.settings_store import get_setting
from app.core.time import to_local, utcnow
from app.events import journal, service
from app.events.journal import fmt_l
from app.events.models import Event
from app.events.schemas import (
    ImpactedTripOut,
    PlanResultOut,
    ProductShortageIn,
    ResolveIn,
    ResolveOut,
    ShortageOut,
    ShortageResolutionIn,
)
from app.loading.models import Loading, LoadingLine
from app.orders import service as orders_service
from app.orders.models import Order
from app.planning import mapping
from app.planning import service as planning_service
from app.planning.checking import load_plan, log_event
from app.planning.models import Plan, Trip, UnservedOrder
from app.planning.violations import rules
from app.referentials.models import Depot, Driver, Product, Station, Truck
from app.stock import service as stock_service
from app.users.models import User

_EPSILON_L = 0.01


@dataclass
class Analysis:
    stock_total_l: float  # déplaçable constaté (dernier inventaire, RS-01)
    loaded_l: float = 0.0  # information : déjà chargé à ce dépôt par les tournées du jour (en transit)
    planned_unloaded_l: float = 0.0
    impacted: list[dict[str, Any]] = field(default_factory=list)

    @property
    def remaining_l(self) -> float:
        """Déplaçable disponible pour les tournées pas encore chargées : le chargé n'en fait plus partie."""
        return round(max(self.stock_total_l, 0.0), 2)

    @property
    def shortfall_l(self) -> float:
        return round(sum(item["shortfall_l"] for item in self.impacted), 2)


def _volume(trip: Trip, product_id: uuid.UUID) -> float:
    return float(sum(d.planned_l for s in trip.stops for d in s.deliveries if d.product_id == product_id))


# --------------------------------------------------------------------------- accès au stock (lot V1)
#
# Pont temporaire : tant que le lot V1 n'a pas livré `app.stock.service` (gabarits qui lèvent
# `NotImplementedError`), on retombe sur les saisies de stock du jour (`daily_depot_stocks`), lues comme
# des inventaires du déplaçable, sans réception ni projection. À retirer à l'intégration de V1.


class _MovableSource:
    """Déplaçable projeté d'un jour, avec cache par (dépôt, produit, heure)."""

    def __init__(self, session: AsyncSession, day: date, exclude_plan_ids: set[uuid.UUID]) -> None:
        self.session = session
        self.day = day
        self.exclude = exclude_plan_ids
        self._legacy: dict | None = None
        self._cache: dict[tuple[uuid.UUID, uuid.UUID, datetime], float | None] = {}

    async def _legacy_value(self, depot_id: uuid.UUID, product_id: uuid.UUID) -> float | None:
        if self._legacy is None:
            self._legacy = await availability_service.current_depot_stocks(self.session, self.day)
        entry = self._legacy.get((depot_id, product_id))
        return float(entry.available_l) if entry is not None else None

    async def projected(self, depot_id: uuid.UUID, product_id: uuid.UUID, at: datetime) -> float | None:
        """RS-07 via `stock.projected_movable` (fonction unique de RM-08 V2, RS-08 et du moteur)."""
        key = (depot_id, product_id, at)
        if key not in self._cache:
            try:
                value = await stock_service.projected_movable(
                    self.session, depot_id, product_id, at, exclude_plan_ids=self.exclude
                )
                self._cache[key] = None if value is None else float(value)
            except NotImplementedError:  # lot V1 non intégré
                self._cache[key] = await self._legacy_value(depot_id, product_id)
        return self._cache[key]


async def _movable_now(
    session: AsyncSession, day: date, depot_id: uuid.UUID, product_id: uuid.UUID, at: datetime
) -> float | None:
    """Déplaçable constaté à `at` (sans réception prévue), `None` si aucun inventaire."""
    try:
        view = await stock_service.depot_stock(session, depot_id, product_id, at)
        return None if view.movable_l is None else float(view.movable_l)
    except NotImplementedError:  # lot V1 non intégré
        entry = (await availability_service.current_depot_stocks(session, day)).get((depot_id, product_id))
        return float(entry.available_l) if entry is not None else None


async def _record_count(
    session: AsyncSession,
    day: date,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    movable_l: float,
    occurred_at: datetime,
    user_id: uuid.UUID,
) -> None:
    """Inventaire du déplaçable (RS-01) ; l'écart d'inventaire (RS-02) est tenu par le module stock."""
    try:
        await stock_service.record_count(session, depot_id, product_id, Decimal(str(movable_l)), occurred_at)
    except NotImplementedError:  # lot V1 non intégré
        await availability_service.record_depot_stock(
            session, depot_id=depot_id, product_id=product_id, day=day, available_l=movable_l, user_id=user_id
        )


# --------------------------------------------------------------------------- analyse


async def current_plans(session: AsyncSession, day: date, *, prefer_draft: bool) -> list[Plan]:
    """Plans de référence du jour : pour chaque lignée de plans calculés ayant une version publiée,
    cette version — ou, avec `prefer_draft`, la nouvelle version en préparation s'il y en a une."""
    rows = await session.execute(
        select(Plan.id, Plan.status, func.coalesce(Plan.root_plan_id, Plan.id))
        .where(Plan.day == day, Plan.kind == PlanKind.COMPUTED, Plan.status != PlanStatus.ARCHIVED)
        .order_by(Plan.version, Plan.id)
    )
    by_root: dict[uuid.UUID, dict[PlanStatus, uuid.UUID]] = {}
    for plan_id, status, root in rows.all():
        by_root.setdefault(root, {})[PlanStatus(status)] = plan_id
    plans = []
    for versions in by_root.values():
        if PlanStatus.PUBLISHED not in versions:
            continue
        chosen = versions[PlanStatus.PUBLISHED]
        if prefer_draft and PlanStatus.DRAFT in versions:
            chosen = versions[PlanStatus.DRAFT]
        plans.append(await load_plan(session, chosen))
    return plans


async def _lineage_plan_ids(session: AsyncSession, plans: list[Plan]) -> set[uuid.UUID]:
    """Toutes les versions des lignées examinées : leurs chargements sont comptés ici, tournée par
    tournée, et ne doivent pas être déduits une seconde fois par la projection (RS-07)."""
    roots = {p.root_plan_id or p.id for p in plans}
    if not roots:
        return set()
    rows = await session.execute(select(Plan.id).where(func.coalesce(Plan.root_plan_id, Plan.id).in_(roots)))
    return set(rows.scalars())


async def _loaded_trip_ids(session: AsyncSession, plans: list[Plan]) -> set[uuid.UUID]:
    """Tournées dont le chargement est fait : statut `LOADED_TRIP_STATUSES` (comme RM-08 V2), ou bon de
    chargement déjà enregistré (le produit a quitté le déplaçable, mouvement `loading`)."""
    trips = [t for p in plans for t in p.trips]
    loaded = {t.id for t in trips if TripStatus(t.status) in rules.LOADED_TRIP_STATUSES}
    ids = [t.id for t in trips if t.id not in loaded]
    if ids:
        rows = await session.execute(select(Loading.trip_id).where(Loading.trip_id.in_(ids)))
        loaded |= set(rows.scalars())
    return loaded


async def _pending_volumes(
    session: AsyncSession, plans: list[Plan], day: date, product_id: uuid.UUID
) -> tuple[dict[uuid.UUID, float], set[uuid.UUID]]:
    """Volume du produit que chaque tournée doit encore prendre au déplaçable de son dépôt (même
    définition que RM-08 V2 : `rules.depot_pending_volumes`), et les tournées déjà chargées."""
    loaded = await _loaded_trip_ids(session, plans)
    tz_name = await get_setting(session, "timezone")
    pending: dict[uuid.UUID, float] = {}
    for plan in plans:
        for trip in plan.trips:
            domain_trip = mapping.trip_to_domain(trip, day, tz_name)
            domain_trip.loaded = domain_trip.loaded or trip.id in loaded
            volume = rules.depot_pending_volumes(domain_trip).get(str(product_id), 0.0)
            if volume > 0:
                pending[trip.id] = volume
    return pending, loaded


async def _loaded_out_l(session: AsyncSession, trips: list[Trip], product_id: uuid.UUID) -> float:
    """Information : volume du produit sorti du dépôt par les tournées déjà chargées — le plus grand du
    volume planifié actuel et du volume planifié au chargement (`loading_lines.planned_l`), car une
    tournée chargée a pu perdre ses livraisons depuis (panne, RM-19) : ce produit est en transit."""
    volumes = {t.id: _volume(t, product_id) for t in trips}
    if volumes:
        rows = await session.execute(
            select(Loading.trip_id, func.sum(LoadingLine.planned_l))
            .join(LoadingLine, LoadingLine.loading_id == Loading.id)
            .where(Loading.trip_id.in_(list(volumes)), LoadingLine.product_id == product_id)
            .group_by(Loading.trip_id)
        )
        for trip_id, at_loading in rows.all():
            if at_loading is not None:
                volumes[trip_id] = max(volumes[trip_id], float(at_loading))
    return round(sum(volumes.values()), 2)


async def _labels(session: AsyncSession, model: type, ids: set) -> dict:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    rows = await session.execute(select(model).where(model.id.in_(ids)))
    return {row.id: row for row in rows.scalars()}


def _loading_time(trip: Trip, fallback: datetime) -> datetime:
    """Heure du chargement d'une tournée pour la projection : arrivée prévue au dépôt."""
    return trip.planned_start_at or fallback


async def analyse(
    session: AsyncSession,
    plans: list[Plan],
    day: date,
    depot_id: uuid.UUID,
    product_id: uuid.UUID,
    stock_total_l: float,
) -> Analysis:
    """Tournées impactées (RS-08, même calcul que RM-08 V2) : chaque tournée pas encore chargée prend,
    dans l'ordre de son arrivée au dépôt, le déplaçable projeté à cette heure moins ce que les
    précédentes ont pris. `stock_total_l` : déplaçable constaté (affiché ; repli si aucune projection)."""
    analysis = Analysis(stock_total_l=stock_total_l)
    now = utcnow()
    pending, loaded = await _pending_volumes(session, plans, day, product_id)
    source = _MovableSource(session, day, await _lineage_plan_ids(session, plans))
    waiting: list[tuple[Plan, Trip, float]] = []
    planned_by_depot: dict[uuid.UUID, float] = {}
    gone: list[Trip] = []
    for plan in plans:
        for trip in plan.trips:
            if trip.id in loaded:
                if trip.depot_id == depot_id:
                    gone.append(trip)
                continue
            volume = pending.get(trip.id, 0.0)
            if volume <= 0:
                continue
            planned_by_depot[trip.depot_id] = planned_by_depot.get(trip.depot_id, 0.0) + volume
            if trip.depot_id == depot_id:
                waiting.append((plan, trip, volume))
    analysis.loaded_l = await _loaded_out_l(session, gone, product_id)
    analysis.planned_unloaded_l = round(sum(v for _, _, v in waiting), 2)

    waiting.sort(key=lambda x: (x[1].planned_start_at is None, x[1].planned_start_at, x[1].seq))
    demands = []
    for _, trip, volume in waiting:
        available = await source.projected(depot_id, product_id, _loading_time(trip, now))
        demands.append((volume, stock_total_l if available is None else available))
    covered_by_trip = rules.depot_stock_coverage(demands)
    short = [
        (plan, trip, volume, round(covered, 2))
        for (plan, trip, volume), covered in zip(waiting, covered_by_trip, strict=True)
        if volume - covered > _EPSILON_L
    ]
    if not short:
        return analysis

    trucks = await _labels(session, Truck, {t.truck_id for _, t, _, _ in short})
    drivers = await _labels(session, Driver, {t.driver_id for _, t, _, _ in short})
    stations = await _labels(session, Station, {s.station_id for _, t, _, _ in short for s in t.stops})
    orders = await _labels(
        session, Order, {d.order_id for _, t, _, _ in short for s in t.stops for d in s.deliveries}
    )
    depots = (
        (
            await session.execute(
                select(Depot)
                .where(Depot.deleted_at.is_(None), Depot.active.is_(True), Depot.id != depot_id)
                .order_by(Depot.code)
            )
        )
        .scalars()
        .all()
    )
    for plan, trip, volume, covered in short:
        alternatives = []
        for depot in depots:
            # Dépôt de repli : déplaçable projeté à l'heure de la tournée, moins ce que les tournées pas
            # encore chargées des plans examinés y prennent déjà.
            available = await source.projected(depot.id, product_id, _loading_time(trip, now))
            planned = round(planned_by_depot.get(depot.id, 0.0), 2)
            remaining = round(available - planned, 2) if available is not None else None
            alternatives.append(
                {
                    "depot_id": str(depot.id),
                    "code": depot.code,
                    "name": depot.name,
                    "available_l": None if available is None else round(available, 2),
                    "planned_l": planned,
                    "remaining_l": remaining,
                    "sufficient": remaining >= volume - _EPSILON_L if remaining is not None else None,
                }
            )
        options = ["postpone"]
        if covered > _EPSILON_L:
            options.insert(0, "reduce")
        if alternatives:
            options.append("change_depot")
        truck = trucks.get(trip.truck_id)
        driver = drivers.get(trip.driver_id)
        lines = []
        for stop in sorted(trip.stops, key=lambda s: s.seq):
            station = stations.get(stop.station_id)
            for delivery in stop.deliveries:
                if delivery.product_id != product_id:
                    continue
                order = orders.get(delivery.order_id)
                lines.append(
                    {
                        "order_id": str(delivery.order_id),
                        "stop_id": str(stop.id),
                        "station_code": station.code if station else None,
                        "station_name": station.name if station else None,
                        "planned_l": float(delivery.planned_l),
                        "requested_l": float(order.requested_l) if order else None,
                        "priority": str(order.priority.value) if order else None,
                    }
                )
        analysis.impacted.append(
            {
                "plan_id": str(plan.id),
                "root_plan_id": str(plan.root_plan_id or plan.id),
                "plan_version": plan.version,
                "plan_status": PlanStatus(plan.status).value,
                "trip_id": str(trip.id),
                "trip_seq": trip.seq,
                "status": TripStatus(trip.status).value,
                "truck_plate": truck.plate if truck else None,
                "driver_name": driver.full_name if driver else None,
                "planned_start_at": trip.planned_start_at.isoformat() if trip.planned_start_at else None,
                "planned_l": round(volume, 2),
                "covered_l": covered,
                "shortfall_l": round(volume - covered, 2),
                "options": options,
                "orders": lines,
                "alternative_depots": alternatives,
                "resolution": None,
            }
        )
    return analysis


def _out(event_out, payload: dict[str, Any], analysis: Analysis, status: str, **extra) -> dict[str, Any]:
    return dict(
        event=event_out,
        status=status,
        day=date.fromisoformat(payload["day"]),
        depot_id=payload["depot_id"],
        depot_code=payload["depot_code"],
        product_id=payload["product_id"],
        product_code=payload["product_code"],
        previous_available_l=payload.get("previous_available_l"),
        new_available_l=analysis.stock_total_l,
        loaded_l=analysis.loaded_l,
        remaining_l=analysis.remaining_l,
        planned_unloaded_l=analysis.planned_unloaded_l,
        shortfall_l=analysis.shortfall_l,
        impacted_trips=[ImpactedTripOut(**item) for item in analysis.impacted],
        **extra,
    )


# --------------------------------------------------------------------------- déclaration (Supply)


async def declare(session: AsyncSession, payload: ProductShortageIn, user: User) -> ShortageOut:
    depot = await session.get(Depot, payload.depot_id)
    if depot is None or depot.deleted_at is not None:
        raise NotFoundError("Dépôt introuvable.", details=[{"depot_id": str(payload.depot_id)}])
    product = await session.get(Product, payload.product_id)
    if product is None or product.deleted_at is not None:
        raise NotFoundError("Produit introuvable.", details=[{"product_id": str(payload.product_id)}])
    day = payload.day or to_local(utcnow(), await get_setting(session, "timezone")).date()
    new_l = round(float(payload.new_available_l), 2)

    occurred_at = payload.occurred_at or utcnow()

    # Inventaire du déplaçable (RS-01) : jamais refusé, même inférieur au déjà chargé (RS-08).
    previous_l = await _movable_now(session, day, depot.id, product.id, occurred_at)
    await _record_count(session, day, depot.id, product.id, new_l, occurred_at, user.id)
    plans = await current_plans(session, day, prefer_draft=False)
    analysis = await analyse(session, plans, day, depot.id, product.id, new_l)

    status = "open" if analysis.impacted else "no_impact"
    before = fmt_l(previous_l) if previous_l is not None else "non renseigné"
    summary = (
        f"Stock déplaçable de {product.code} au dépôt {depot.code} : {before} → {fmt_l(new_l)} "
        f"(hors produit déjà chargé : {fmt_l(analysis.loaded_l)} en transit ou livré ; "
        f"{fmt_l(analysis.planned_unloaded_l)} encore à charger). "
    )
    if analysis.impacted:
        seqs = ", ".join(str(item["trip_seq"]) for item in analysis.impacted)
        summary += (
            f"{len(analysis.impacted)} tournée(s) impactée(s) (n° {seqs}), il manque "
            f"{fmt_l(analysis.shortfall_l)} : le dispatcher doit réduire, reporter ou changer de dépôt."
        )
    else:
        summary += "Aucune tournée impactée."
    impacted_plans = {item["plan_id"] for item in analysis.impacted} or {str(p.id) for p in plans}
    event = Event(
        day=day,
        plan_id=uuid.UUID(next(iter(impacted_plans))) if len(impacted_plans) == 1 else None,
        trip_id=None,
        type=EventType.PRODUCT_SHORTAGE,
        payload={
            "action": "declared",
            "summary": summary,
            "status": status,
            "comment": payload.comment,
            "day": day.isoformat(),
            "depot_id": str(depot.id),
            "depot_code": depot.code,
            "product_id": str(product.id),
            "product_code": product.code,
            "previous_available_l": previous_l,
            "new_available_l": new_l,
            "loaded_l": analysis.loaded_l,
            "remaining_l": analysis.remaining_l,
            "planned_unloaded_l": analysis.planned_unloaded_l,
            "shortfall_l": analysis.shortfall_l,
            "impacted_trips": analysis.impacted,
            "related_trip_ids": [item["trip_id"] for item in analysis.impacted],
            "resolutions": [],
        },
        occurred_at=occurred_at,
        actor_id=user.id,
    )
    session.add(event)
    await session.flush()
    event_out = (await journal.events_out(session, [event]))[0]
    return ShortageOut(**_out(event_out, event.payload, analysis, status))


# --------------------------------------------------------------------------- suivi et résolution


async def _shortage_event(session: AsyncSession, event_id: uuid.UUID, *, lock: bool = False) -> Event:
    event = await journal.get_event(session, event_id, lock=lock)
    if event.type != EventType.PRODUCT_SHORTAGE or (event.payload or {}).get("action") != "declared":
        raise ConflictError(
            "Cet événement n'est pas une pénurie produit : il n'a rien à résoudre.",
            code="event_not_resolvable",
        )
    return event


async def _live(session: AsyncSession, payload: dict[str, Any]) -> Analysis:
    """État courant de la pénurie : déplaçable constaté maintenant (dernier inventaire), versions en
    préparation comprises."""
    day = date.fromisoformat(payload["day"])
    depot_id, product_id = uuid.UUID(payload["depot_id"]), uuid.UUID(payload["product_id"])
    movable = await _movable_now(session, day, depot_id, product_id, utcnow())
    stock = movable if movable is not None else float(payload["new_available_l"])
    plans = await current_plans(session, day, prefer_draft=True)
    return await analyse(session, plans, day, depot_id, product_id, stock)


async def impact(session: AsyncSession, event_id: uuid.UUID) -> ShortageOut:
    """Tournées encore impactées par une pénurie déclarée, avec leurs options (lecture seule)."""
    event = await _shortage_event(session, event_id)
    payload = event.payload
    analysis = await _live(session, payload)
    status = payload.get("status", "open")
    if status == "open" and not analysis.impacted:
        status = "resolved"
    event_out = (await journal.events_out(session, [event]))[0]
    return ShortageOut(**_out(event_out, payload, analysis, status))


def _liters(value: float) -> Decimal:
    return Decimal(str(round(float(value), 2)))


def _product_lines(trip: Trip, product_id: uuid.UUID) -> list[tuple[Any, Any]]:
    return [
        (stop, d)
        for stop in sorted(trip.stops, key=lambda s: s.seq)
        for d in list(stop.deliveries)
        if d.product_id == product_id
    ]


def _drop_empty(plan: Plan, trip: Trip) -> bool:
    """Retire les arrêts sans livraison ; une tournée sans arrêt est retirée du plan. Renvoie vrai
    si la tournée a été retirée."""
    for stop in [s for s in trip.stops if not s.deliveries]:
        trip.stops.remove(stop)
    for index, stop in enumerate(sorted(trip.stops, key=lambda s: s.seq), start=1):
        stop.seq = index
    if not trip.stops:
        plan.trips.remove(trip)
        return True
    return False


async def _reduce(
    session: AsyncSession,
    plan: Plan,
    trip: Trip,
    decision: ShortageResolutionIn,
    payload: dict[str, Any],
) -> dict[str, Any]:
    product_id = uuid.UUID(payload["product_id"])
    lines = _product_lines(trip, product_id)
    need = float(sum(d.planned_l for _, d in lines))
    changes = []
    if decision.deliveries:
        by_order = {d.order_id: d for _, d in lines}
        for item in decision.deliveries:
            delivery = by_order.get(item.order_id)
            if delivery is None:
                raise ValidationAppError(
                    f"La commande {item.order_id} n'est pas livrée en {payload['product_code']} par la "
                    f"tournée {trip.seq}.",
                    details=[{"field": "deliveries", "order_id": str(item.order_id)}],
                )
            if item.planned_l > float(delivery.planned_l) + _EPSILON_L:
                raise ValidationAppError(
                    "Une réduction ne peut pas augmenter le volume planifié "
                    f"({fmt_l(delivery.planned_l)} pour cette commande).",
                    details=[{"field": "deliveries", "order_id": str(item.order_id)}],
                )
            changes.append((delivery, float(delivery.planned_l), item.planned_l))
    else:
        # Même calcul que `GET /events/{id}/impact` : ce que l'analyse annonce comme couvert pour
        # cette tournée est ce que la réduction accorde, quel que soit l'ordre de traitement.
        live = await _live(session, payload)
        entry = next((item for item in live.impacted if item["trip_id"] == str(trip.id)), None)
        target = need if entry is None else float(entry["covered_l"])
        if target <= _EPSILON_L:
            raise ValidationAppError(
                f"Il ne reste plus de {payload['product_code']} pour la tournée {trip.seq} : la réduction "
                "est impossible, reportez les commandes ou changez de dépôt.",
                code="nothing_left_to_load",
            )
        if target >= need - _EPSILON_L:
            raise ConflictError(
                f"Le stock couvre déjà la tournée {trip.seq} : il n'y a rien à réduire.",
                code="trip_not_impacted",
            )
        factor = target / need
        # Réduction proportionnelle, arrondie au litre inférieur.
        changes = [(d, float(d.planned_l), float(math.floor(float(d.planned_l) * factor))) for _, d in lines]
    detail = []
    for delivery, before, after in changes:
        detail.append({"order_id": str(delivery.order_id), "from_l": before, "to_l": after})
        if after <= 0:
            stop = next(s for s in trip.stops if delivery in s.deliveries)
            stop.deliveries.remove(delivery)
        else:
            delivery.planned_l = _liters(after)
    removed = _drop_empty(plan, trip)
    after_total = round(need - sum(c[1] - c[2] for c in changes), 2)
    return {
        "deliveries": detail,
        "from_l": round(need, 2),
        "to_l": after_total,
        "trip_removed": removed,
        "text": f"volume de {payload['product_code']} réduit de {fmt_l(need)} à {fmt_l(after_total)}",
    }


async def _postpone(
    session: AsyncSession,
    plan: Plan,
    trip: Trip,
    decision: ShortageResolutionIn,
    payload: dict[str, Any],
) -> dict[str, Any]:
    product_id = uuid.UUID(payload["product_id"])
    lines = _product_lines(trip, product_id)
    on_trip = {d.order_id for _, d in lines}
    wanted = set(decision.order_ids) if decision.order_ids else on_trip
    unknown = wanted - on_trip
    if unknown:
        raise ValidationAppError(
            f"Seules les commandes de {payload['product_code']} de la tournée {trip.seq} peuvent être "
            "reportées au titre de cette pénurie.",
            details=[{"field": "order_ids", "order_id": str(o)} for o in sorted(unknown, key=str)],
        )
    volume = 0.0
    for stop, delivery in lines:
        if delivery.order_id in wanted:
            volume += float(delivery.planned_l)
            stop.deliveries.remove(delivery)
    removed = _drop_empty(plan, trip)
    # Report explicite (F6.3) : machine à états des commandes (lot L4).
    await orders_service.mark_postponed(session, sorted(wanted, key=str))
    listed = {u.order_id for u in plan.unserved}
    for order_id in sorted(wanted - listed, key=str):
        plan.unserved.append(
            UnservedOrder(
                order_id=order_id,
                reason_code=UnservedReason.DEPOT_STOCK,
                reason_text=f"Commande reportée : {payload['product_code']} indisponible au dépôt "
                f"{payload['depot_code']}.",
            )
        )
    return {
        "order_ids": [str(o) for o in sorted(wanted, key=str)],
        "postponed_l": round(volume, 2),
        "trip_removed": removed,
        "text": f"{len(wanted)} commande(s) de {payload['product_code']} reportée(s) ({fmt_l(volume)})"
        + (" ; la tournée, vide, est supprimée" if removed else ""),
    }


async def _change_depot(
    session: AsyncSession, trip: Trip, decision: ShortageResolutionIn, payload: dict[str, Any]
) -> dict[str, Any]:
    if decision.depot_id is None:
        raise ValidationAppError(
            "Indiquez le nouveau dépôt de chargement.",
            details=[{"field": "depot_id", "message": "Champ obligatoire pour « change_depot »."}],
        )
    depot = await session.get(Depot, decision.depot_id)
    if depot is None or depot.deleted_at is not None or not depot.active:
        raise NotFoundError("Dépôt introuvable ou inactif.", details=[{"depot_id": str(decision.depot_id)}])
    if depot.id == trip.depot_id:
        raise ValidationAppError(
            "Le nouveau dépôt doit être différent du dépôt en pénurie.",
            details=[{"field": "depot_id", "message": "Dépôt identique."}],
        )
    trip.depot_id = depot.id
    return {
        "from_depot_code": payload["depot_code"],
        "to_depot_id": str(depot.id),
        "to_depot_code": depot.code,
        "trip_removed": False,
        "text": f"chargement déplacé du dépôt {payload['depot_code']} au dépôt {depot.code}",
    }


async def resolve(session: AsyncSession, event_id: uuid.UUID, body: ResolveIn) -> ResolveOut:
    event = await _shortage_event(session, event_id, lock=True)
    payload = dict(event.payload)
    if payload.get("status") != "open":
        raise ConflictError(
            "Cette pénurie n'a pas (ou plus) de tournée à traiter.",
            code="shortage_not_open",
            details=[{"status": payload.get("status")}],
        )
    depot_id, product_id = uuid.UUID(payload["depot_id"]), uuid.UUID(payload["product_id"])
    if len({r.trip_id for r in body.resolutions}) != len(body.resolutions):
        raise ValidationAppError("Une tournée figure deux fois dans les décisions.")

    working: dict[uuid.UUID, service.Located] = {}
    records: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for decision in body.resolutions:
        located = await service.locate(
            session, decision.trip_id, reason="Pénurie produit au dépôt", follow_archived=True
        )
        plan, trip = located.plan, located.trip
        working.setdefault(plan.id, located)
        if trip.depot_id != depot_id or _volume(trip, product_id) <= 0:
            raise ConflictError(
                f"La tournée {trip.seq} ne charge pas (ou plus) de {payload['product_code']} au dépôt "
                f"{payload['depot_code']}.",
                code="trip_not_concerned",
            )
        if trip.id in await _loaded_trip_ids(session, [plan]):
            raise ConflictError(
                f"La tournée {trip.seq} est déjà chargée : elle n'est pas concernée par la pénurie.",
                code="trip_already_loaded",
            )
        if any(s.status != StopStatus.PENDING for s in trip.stops):
            raise ConflictError(f"La tournée {trip.seq} a déjà des arrêts réalisés.", code="trip_started")
        trip_id, trip_seq = trip.id, trip.seq
        if decision.action == "reduce":
            detail = await _reduce(session, plan, trip, decision, payload)
        elif decision.action == "postpone":
            detail = await _postpone(session, plan, trip, decision, payload)
        else:
            detail = await _change_depot(session, trip, decision, payload)
        await session.flush()
        records.setdefault(plan.id, []).append(
            {
                "action": decision.action,
                "trip_seq": trip_seq,
                "trip_id": None if detail["trip_removed"] else str(trip_id),
                "source_trip_id": str(decision.trip_id),
                "root_plan_id": str(plan.root_plan_id or plan.id),
                "plan_id": str(plan.id),
                "plan_version": plan.version,
                "at": utcnow().isoformat(),
                **detail,
            }
        )

    # Commandes reportées : les autres brouillons qui les portent sont recontrôlés (lot L5).
    postponed = [uuid.UUID(o) for rows in records.values() for r in rows for o in r.get("order_ids", [])]
    await planning_service.recheck_drafts_for_orders(session, postponed)

    results: list[PlanResultOut] = []
    for plan_id, located in working.items():
        await planning_service.recheck_plan(session, plan_id)
        plan = await load_plan(session, plan_id)
        publish = service.will_publish(plan, body.publish, located.created)
        parts = "; ".join(f"tournée {r['trip_seq']} — {r['text']}" for r in records[plan_id])
        edit = log_event(
            session,
            plan,
            EventType.MANUAL_EDIT,
            {
                "action": "shortage_resolution",
                "summary": f"Pénurie de {payload['product_code']} au dépôt {payload['depot_code']} : "
                f"{parts}. " + service.status_sentence(plan, publish),
                "shortage_event_id": str(event.id),
                "depot_code": payload["depot_code"],
                "product_code": payload["product_code"],
                "resolutions": records[plan_id],
                "related_trip_ids": sorted(
                    {x for r in records[plan_id] for x in (r["trip_id"], r["source_trip_id"]) if x}
                ),
                "published": publish,
            },
        )
        if body.occurred_at is not None:
            edit.occurred_at = body.occurred_at
        await session.flush()
        results.append(
            await service.plan_result(
                session, plan_id, publish=publish, created=located.created, previous=located.previous
            )
        )

    # Mise à jour de l'alerte : décisions prises, tournées encore à traiter, statut.
    done = [r for rows in records.values() for r in rows]
    entries = [dict(item) for item in payload.get("impacted_trips", [])]
    for record in done:
        for entry in entries:
            same_trip = entry["trip_id"] == record["source_trip_id"] or entry.get("current_trip_id") in (
                record["source_trip_id"],
                record["trip_id"],
            )
            same_seq = (
                entry.get("root_plan_id") == record["root_plan_id"]
                and entry["trip_seq"] == record["trip_seq"]
            )
            if same_trip or same_seq:
                entry["resolution"] = {k: v for k, v in record.items() if k != "text"} | {
                    "summary": record["text"]
                }
                entry["current_trip_id"] = record["trip_id"]
    analysis = await _live(session, payload)
    status = "open" if analysis.impacted else "resolved"
    payload.update(
        impacted_trips=entries,
        resolutions=[*payload.get("resolutions", []), *done],
        open_trips=analysis.impacted,
        status=status,
        related_trip_ids=sorted(
            {*payload.get("related_trip_ids", []), *(r["trip_id"] for r in done if r["trip_id"])}
        ),
    )
    if status == "resolved":
        payload["resolved_at"] = utcnow().isoformat()
    event.payload = payload
    await session.flush()
    event_out = (await journal.events_out(session, [event]))[0]
    return ResolveOut(**_out(event_out, payload, analysis, status, results=results))
