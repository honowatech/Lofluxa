"""Commandes du jour (F3) : machine à états des statuts et contrôle à la confirmation (F3.4).

Fonctions réutilisables par les autres lots
-------------------------------------------
Toutes prennent la session du lot appelant, modifient les objets par l'ORM, font un `flush`
et ne valident jamais la transaction (c'est l'appelant qui décide). Une transition interdite
lève `ConflictError` (409, code `invalid_order_transition`) et ne modifie rien. Elles sont
idempotentes : une commande déjà dans le statut visé est laissée telle quelle.

    await mark_planned(session, order_ids)      # publication d'un plan      confirmed → planned
    await mark_loaded(session, order_ids)       # chargement enregistré      planned   → loaded
    await mark_delivered(session, order_ids)    # livraison enregistrée      loaded    → delivered
    await mark_fully_delivered(session, ids)    # commande entièrement livrée (RM-16, lot L6)
                                                #   confirmed | planned | loaded → delivered
    await release_to_confirmed(session, ids)    # retirée d'un plan publié,  planned | loaded → confirmed
                                                #   ou arrêt non livré
    await mark_postponed(session, order_ids)    # report explicite (RM-15, F6.3)
                                                #   draft | confirmed | planned → postponed
    await set_orders_status(session, order_ids, target)   # forme générale des fonctions ci-dessus

Variante synchrone pour les tâches Celery : `set_orders_status_sync(session, order_ids, target)`.
Sur un objet déjà chargé : `apply_status(order, target)` (pure, sans accès base).
Lecture de la table des transitions : `ALLOWED_TRANSITIONS`, `can_transition(current, target)`.

Journée de référence (F8.1) : `not_reference_order()` — condition SQL à ajouter à toute lecture de
commandes « à exploiter » (les commandes importées avec une journée de référence n'en sont pas) ;
`await reference_order_ids(session, orders)` ; volumes livrés : `await delivered_volumes(session, ids)`.

Commandes à replanifier (RJ-04, lot V5) : `await orders_to_replan(session, day)` → `[ReplanCandidate]` ;
`await replan_order(session, order, day)` reconfirme une commande sur une nouvelle date (voir plus bas).

Contrôle F3.4 : `await check_tank_capacity(session, station_id, product_id, requested_l)` ;
avertissements à afficher en lecture : `await order_warnings(session, orders)`
→ {order_id: [{code, message}]}.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.enums import ImportKind, OrderPriority, OrderStatus, PlanKind, PlanStatus, StopStatus
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.imports.models import ImportBatch
from app.orders.models import Order
from app.planning.models import Plan, Stop, StopDelivery, Trip
from app.referentials.models import StationTank

S = OrderStatus

# Machine à états (F3.3). Source de vérité unique des transitions de statut d'une commande.
ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    S.DRAFT: frozenset({S.CONFIRMED, S.CANCELLED, S.POSTPONED}),
    S.CONFIRMED: frozenset({S.PLANNED, S.CANCELLED, S.POSTPONED}),
    S.PLANNED: frozenset({S.LOADED, S.CONFIRMED, S.POSTPONED}),
    S.LOADED: frozenset({S.DELIVERED, S.CONFIRMED}),
    S.DELIVERED: frozenset(),
    S.CANCELLED: frozenset(),
    S.POSTPONED: frozenset(),
}

# Statuts dans lesquels le dispatcher peut encore modifier, annuler ou reporter lui-même une commande.
EDITABLE_STATUSES = frozenset({S.DRAFT, S.CONFIRMED})

STATUS_FR = {
    S.DRAFT: "brouillon",
    S.CONFIRMED: "confirmée",
    S.PLANNED: "planifiée",
    S.LOADED: "chargée",
    S.DELIVERED: "livrée",
    S.CANCELLED: "annulée",
    S.POSTPONED: "reportée",
}


def can_transition(current: OrderStatus, target: OrderStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[OrderStatus(current)]


def transition_error(order: Order, target: OrderStatus) -> ConflictError:
    return ConflictError(
        f"Transition interdite : une commande « {STATUS_FR[order.status]} » "
        f"ne peut pas passer à « {STATUS_FR[target]} ».",
        code="invalid_order_transition",
        details=[{"order_id": str(order.id), "from": order.status.value, "to": target.value}],
    )


def apply_status(order: Order, target: OrderStatus, *, idempotent: bool = True) -> bool:
    """Fait passer `order` à `target` si la machine à états l'autorise.

    Renvoie True si le statut a changé. Avec `idempotent=True`, une commande déjà dans le statut
    visé est laissée telle quelle (False) ; sinon c'est une transition interdite.
    """
    target = OrderStatus(target)
    if order.status == target and idempotent:
        return False
    if not can_transition(order.status, target):
        raise transition_error(order, target)
    order.status = target
    return True


def _apply_all(orders: list[Order], order_ids: list[uuid.UUID], target: OrderStatus) -> list[Order]:
    by_id = {order.id: order for order in orders}
    missing = [oid for oid in order_ids if oid not in by_id]
    if missing:
        raise NotFoundError("Commande introuvable.", details=[{"order_id": str(oid)} for oid in missing])
    target = OrderStatus(target)
    # Tout ou rien : on vérifie toutes les transitions avant d'en appliquer une seule.
    for order in orders:
        if order.status != target and not can_transition(order.status, target):
            raise transition_error(order, target)
    for order in orders:
        apply_status(order, target)
    return [by_id[oid] for oid in order_ids]


async def set_orders_status(
    session: AsyncSession, order_ids: Iterable[uuid.UUID], target: OrderStatus
) -> list[Order]:
    """Change le statut d'un lot de commandes (tout ou rien). Renvoie les commandes, dans l'ordre demandé."""
    ids = list(dict.fromkeys(order_ids))
    if not ids:
        return []
    rows = (await session.execute(select(Order).where(Order.id.in_(ids)).with_for_update())).scalars().all()
    orders = _apply_all(list(rows), ids, target)
    await session.flush()
    return orders


def set_orders_status_sync(
    session: Session, order_ids: Iterable[uuid.UUID], target: OrderStatus
) -> list[Order]:
    """Variante synchrone de `set_orders_status` (tâches Celery, scripts)."""
    ids = list(dict.fromkeys(order_ids))
    if not ids:
        return []
    rows = session.execute(select(Order).where(Order.id.in_(ids)).with_for_update()).scalars().all()
    orders = _apply_all(list(rows), ids, target)
    session.flush()
    return orders


async def mark_planned(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Publication d'un plan : `confirmed → planned`."""
    return await set_orders_status(session, order_ids, S.PLANNED)


async def mark_loaded(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Chargement enregistré au dépôt : `planned → loaded`."""
    return await set_orders_status(session, order_ids, S.LOADED)


async def mark_delivered(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Livraison enregistrée en station : `loaded → delivered`."""
    return await set_orders_status(session, order_ids, S.DELIVERED)


# Statuts d'où une commande **entièrement livrée** peut passer à `delivered` (lot L6, RM-16). Une
# commande planifiée en plusieurs fois reste `confirmed` (reliquat à replanifier) ou `planned` tant
# que tout n'est pas livré : sa dernière livraison la clôt sans passer par `loaded`.
FULLY_DELIVERED_FROM = frozenset({S.CONFIRMED, S.PLANNED, S.LOADED})


async def mark_fully_delivered(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Commande entièrement livrée (somme des livraisons réelles ≥ volume demandé) :
    `confirmed | planned | loaded → delivered`. Tout ou rien, idempotente ; les autres statuts
    lèvent `ConflictError` (409 `invalid_order_transition`). C'est l'appelant (enregistrement des
    livraisons, lot L6) qui établit que la commande est entièrement livrée."""
    ids = list(dict.fromkeys(order_ids))
    if not ids:
        return []
    rows = (await session.execute(select(Order).where(Order.id.in_(ids)).with_for_update())).scalars().all()
    by_id = {order.id: order for order in rows}
    missing = [oid for oid in ids if oid not in by_id]
    if missing:
        raise NotFoundError("Commande introuvable.", details=[{"order_id": str(oid)} for oid in missing])
    for order in rows:
        if order.status != S.DELIVERED and order.status not in FULLY_DELIVERED_FROM:
            raise transition_error(order, S.DELIVERED)
    for order in rows:
        order.status = S.DELIVERED
    await session.flush()
    return [by_id[oid] for oid in ids]


async def release_to_confirmed(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Commande sortie d'un plan publié ou non livrée : `planned | loaded → confirmed` (à replanifier)."""
    return await set_orders_status(session, order_ids, S.CONFIRMED)


async def mark_postponed(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> list[Order]:
    """Report explicite (RM-15, F6.3) : `draft | confirmed | planned → postponed`."""
    return await set_orders_status(session, order_ids, S.POSTPONED)


# --- F3.4 : contrôle à la confirmation -------------------------------------------------------


@dataclass(slots=True)
class TankCheck:
    """Résultat du contrôle F3.4 : `blocking` (message) si le volume dépasse, sinon avertissements."""

    blocking: str | None = None
    max_l: float | None = None
    warnings: list[dict[str, str]] = field(default_factory=list)


def _fmt_l(value: Decimal | float) -> str:
    return f"{float(value):,.0f}".replace(",", " ")


def evaluate_tank(tank: StationTank | None, requested_l: Decimal | float) -> TankCheck:
    """F3.4 (décision provisoire S1), sans accès base : volume demandé ≤ capacité de cuve − stock de
    sécurité si la cuve existe pour (station, produit) ; sinon avertissement non bloquant."""
    if tank is None:
        return TankCheck(
            warnings=[
                {
                    "code": "tank_unknown",
                    "message": "Cuve non renseignée pour cette station et ce produit : "
                    "le volume demandé n'a pas pu être contrôlé.",
                }
            ]
        )
    max_l = Decimal(tank.capacity_l) - Decimal(tank.safety_stock_l or 0)
    if Decimal(str(requested_l)) > max_l:
        return TankCheck(
            blocking=(
                f"Volume demandé ({_fmt_l(requested_l)} L) supérieur au volume recevable par la cuve "
                f"({_fmt_l(max_l)} L = capacité {_fmt_l(tank.capacity_l)} L − stock de sécurité "
                f"{_fmt_l(tank.safety_stock_l or 0)} L)."
            ),
            max_l=float(max_l),
        )
    return TankCheck(max_l=float(max_l))


async def check_tank_capacity(
    session: AsyncSession, station_id: uuid.UUID, product_id: uuid.UUID, requested_l: Decimal | float
) -> TankCheck:
    """Contrôle F3.4 d'une commande (voir `evaluate_tank`)."""
    tank = (
        await session.execute(
            select(StationTank).where(
                StationTank.station_id == station_id, StationTank.product_id == product_id
            )
        )
    ).scalar_one_or_none()
    return evaluate_tank(tank, requested_l)


def tank_warnings(order: Order, tanks: Iterable[StationTank]) -> list[dict[str, str]]:
    """Avertissements F3.4 d'une commande à afficher en lecture, à partir des cuves de sa station.
    Vide hors `draft` / `confirmed`.

    `tank_unknown` : cuve non renseignée ; `exceeds_tank_capacity` : volume supérieur au volume
    recevable (la confirmation sera refusée)."""
    if order.status not in EDITABLE_STATUSES:
        return []
    tank = next((t for t in tanks if t.product_id == order.product_id), None)
    check = evaluate_tank(tank, order.requested_l)
    if check.blocking:
        return [{"code": "exceeds_tank_capacity", "message": check.blocking}]
    return check.warnings


async def order_warnings(
    session: AsyncSession, orders: Iterable[Order]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """`tank_warnings` pour un lot de commandes : les cuves sont lues en une seule requête.
    Seules les commandes avec avertissement figurent."""
    concerned = [order for order in orders if order.status in EDITABLE_STATUSES]
    if not concerned:
        return {}
    tanks: dict[uuid.UUID, list[StationTank]] = {}
    for tank in (
        await session.execute(
            select(StationTank).where(StationTank.station_id.in_({o.station_id for o in concerned}))
        )
    ).scalars():
        tanks.setdefault(tank.station_id, []).append(tank)
    result = {order.id: tank_warnings(order, tanks.get(order.station_id, [])) for order in concerned}
    return {order_id: warnings for order_id, warnings in result.items() if warnings}


# --- Journée de référence (F8.1) et volumes livrés ------------------------------------------


def _reference_batches():
    return select(ImportBatch.id).where(ImportBatch.kind == ImportKind.REFERENCE_DAY)


def not_reference_order() -> ColumnElement[bool]:
    """Condition SQL : la commande ne vient pas de l'import d'une journée de référence (F8.1).

    Ces commandes décrivent une journée déjà effectuée (plan `manual_reference`) : elles ne sont pas
    à exploiter et sont écartées par défaut de la liste des commandes et du résumé du jour."""
    return or_(Order.import_batch_id.is_(None), Order.import_batch_id.not_in(_reference_batches()))


async def reference_order_ids(session: AsyncSession, orders: Iterable[Order]) -> set[uuid.UUID]:
    """Parmi `orders`, celles qui viennent d'une journée de référence (une requête pour le lot)."""
    by_batch: dict[uuid.UUID, list[uuid.UUID]] = {}
    for order in orders:
        if order.import_batch_id is not None:
            by_batch.setdefault(order.import_batch_id, []).append(order.id)
    if not by_batch:
        return set()
    batches = await session.execute(_reference_batches().where(ImportBatch.id.in_(by_batch)))
    return {order_id for batch_id in batches.scalars() for order_id in by_batch[batch_id]}


async def delivered_volumes(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, float]:
    """Volume réellement livré par commande (`stop_deliveries.actual_l`) dans les plans calculés
    `published`, hors arrêts sautés. Commande absente du résultat = rien de livré."""
    ids = list(order_ids)
    if not ids:
        return {}
    rows = await session.execute(
        select(StopDelivery.order_id, func.sum(StopDelivery.actual_l))
        .join(Stop, Stop.id == StopDelivery.stop_id)
        .join(Trip, Trip.id == Stop.trip_id)
        .join(Plan, Plan.id == Trip.plan_id)
        .where(
            StopDelivery.order_id.in_(ids),
            StopDelivery.actual_l.is_not(None),
            Plan.status == PlanStatus.PUBLISHED,
            Plan.kind == PlanKind.COMPUTED,
            Stop.status != StopStatus.SKIPPED,
        )
        .group_by(StopDelivery.order_id)
    )
    return {order_id: float(total) for order_id, total in rows.all()}


# --- RJ-04 : commandes à replanifier (lot V5) ------------------------------------------------
#
# Une commande non servie, reportée ou au reliquat non livré d'un jour antérieur reste à servir.
# Elle est proposée « à replanifier » les jours suivants, avec sa date d'origine et son ancienneté,
# jusqu'à ce que le dispatcher la reconfirme sur une nouvelle date.
#
# Replanifier = déplacer la commande elle-même (`day` ← nouvelle date, `origin_day` ← date d'origine,
# statut `confirmed`), sans la dupliquer : le reliquat RM-16 du lot L5 (`planning.service._remainders`,
# demandé − déjà planifié dans les plans publiés, toutes dates confondues) s'applique donc tel quel, et
# seul ce qui n'a pas été livré est replanifié. La priorité (urgente) est conservée.
#
# Statuts concernés : `confirmed` (jamais planifiée, retirée d'un plan, arrêt sauté ou livraison
# partielle) et `postponed` (report RM-15 / F6.3). Pour une commande reportée, la replanification est la
# seule sortie du statut `postponed`, qui reste final pour la machine à états (F3.3).

REPLAN_FROM = frozenset({S.CONFIRMED, S.POSTPONED})
_EPSILON_L = 0.5

REPLAN_REASON_FR = {
    "not_served": "Non servie",
    "postponed": "Reportée",
    "remainder": "Reliquat non livré",
}


@dataclass(slots=True)
class ReplanCandidate:
    order: Order
    origin_day: date
    age_days: int  # jours écoulés depuis la date d'origine
    reason: str  # not_served | postponed | remainder
    remaining_l: float  # volume restant à servir
    delivered_l: float

    @property
    def reason_label(self) -> str:
        return REPLAN_REASON_FR[self.reason]


async def _remaining(session: AsyncSession, orders: list[Order]) -> dict[uuid.UUID, float]:
    """Reste à servir par commande (RM-16, calcul du lot L5), y compris pour une commande reportée."""
    from app.planning import service as planning_service  # import local : planning dépend des commandes

    return await planning_service.order_remainders(session, [o.id for o in orders])


def replan_reason(order: Order, delivered_l: float) -> str:
    if order.status == S.POSTPONED:
        return "postponed"
    return "remainder" if delivered_l > _EPSILON_L else "not_served"


async def orders_to_replan(session: AsyncSession, day: date) -> list[ReplanCandidate]:
    """Commandes de jours antérieurs à `day` encore à servir (RJ-04), urgentes d'abord, puis les plus
    anciennes. Les commandes d'une journée de référence (F8.1) n'en sont jamais."""
    orders = list(
        (
            await session.execute(
                select(Order).where(Order.day < day, Order.status.in_(REPLAN_FROM), not_reference_order())
            )
        ).scalars()
    )
    if not orders:
        return []
    remaining = await _remaining(session, orders)
    delivered = await delivered_volumes(session, [o.id for o in orders])
    candidates = []
    for order in orders:
        left = min(remaining.get(order.id, float(order.requested_l)), float(order.requested_l))
        if left <= _EPSILON_L:
            continue
        done = delivered.get(order.id, 0.0)
        candidates.append(
            ReplanCandidate(
                order=order,
                origin_day=order.first_day,
                age_days=(day - order.first_day).days,
                reason=replan_reason(order, done),
                remaining_l=round(left, 2),
                delivered_l=round(done, 2),
            )
        )
    candidates.sort(
        key=lambda c: (c.order.priority != OrderPriority.URGENT, c.origin_day, c.order.day, str(c.order.id))
    )
    return candidates


async def replan_order(session: AsyncSession, order: Order, day: date) -> bool:
    """Reconfirme `order` sur la date `day` (RJ-04). Renvoie True si la commande a changé.

    Refus (`AppError`, rien n'est modifié) : commande d'une journée de référence, statut autre que
    `confirmed` / `postponed`, nouvelle date antérieure à sa date actuelle, rien à servir, ou volume
    refusé par le contrôle F3.4 (une commande reportée depuis un brouillon n'a jamais été contrôlée).
    Une commande déjà confirmée sur `day` est laissée telle quelle (idempotent)."""
    if await reference_order_ids(session, [order]):
        raise ConflictError(
            "Une commande d'une journée de référence ne se replanifie pas.",
            code="order_reference",
            details=[{"order_id": str(order.id)}],
        )
    if order.status not in REPLAN_FROM:
        raise ConflictError(
            f"Une commande « {STATUS_FR[order.status]} » ne peut pas être replanifiée : seules les "
            "commandes confirmées non servies et les commandes reportées le peuvent.",
            code="order_not_replannable",
            details=[{"order_id": str(order.id), "status": order.status.value}],
        )
    if day < order.day:
        raise ValidationAppError(
            f"La nouvelle date ({day:%d/%m/%Y}) précède la date actuelle de la commande "
            f"({order.day:%d/%m/%Y}).",
            code="replan_day_before_order_day",
            details=[{"order_id": str(order.id), "field": "day", "message": "Date antérieure."}],
        )
    if order.status == S.CONFIRMED and order.day == day:
        return False
    left = (await _remaining(session, [order])).get(order.id, float(order.requested_l))
    if left <= _EPSILON_L:
        raise ConflictError(
            "Rien à replanifier : tout le volume de la commande est déjà planifié ou livré.",
            code="nothing_to_replan",
            details=[{"order_id": str(order.id)}],
        )
    if order.status == S.POSTPONED:
        check = await check_tank_capacity(session, order.station_id, order.product_id, order.requested_l)
        if check.blocking:
            raise ValidationAppError(
                check.blocking,
                code="order_exceeds_tank_capacity",
                details=[{"order_id": str(order.id), "field": "requested_l", "max_l": check.max_l}],
            )
    if order.day != day and order.origin_day is None:
        order.origin_day = order.day
    order.day = day
    # Seule sortie du statut `postponed` (voir l'en-tête de la section) ; `confirmed` reste `confirmed`.
    order.status = S.CONFIRMED
    await session.flush()
    return True
