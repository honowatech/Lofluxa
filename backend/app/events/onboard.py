"""Produit à bord, issue du produit (RS-10 à RS-12) et remise en service d'un camion (RP-06) — lot V4.

Ce module ne tient aucun stock : il passe par le module de stock (lot V1, `app.stock.service` :
`on_board`, `settle_on_board`) et par les indisponibilités datées (lot V5,
`app.availability.periods` : `open_period`, `close_period`), selon les signatures de
`docs/CONTRATS.md` §9. En attendant leur intégration :

- la **lecture** du produit à bord est tolérante : tant que le lot V1 lève `NotImplementedError`, un
  camion est vu sans produit à bord (la panne au rechargement, RP-01, fonctionne comme avant) ;
- l'**indisponibilité jusqu'à remise en service** n'est ouverte que si le module du lot V5 existe ; la
  marque du jour (`daily_resource_status`) reste posée dans tous les cas (RM-04 du jour) ;
- les **écritures** de stock (transbordement, perte, retour en cuve) exigent le lot V1.

La compatibilité des compartiments (RM-05/06/07) est jugée par les prédicats de `rules.py`
(`compartment_can_load`), jamais recodée ici.
"""

from __future__ import annotations

import importlib
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import ModuleType
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.availability.models import DailyResourceStatus
from app.core.context import current_user_id
from app.core.enums import BreakdownOption, EventType, OnBoardOutcome, Severity
from app.core.errors import ConflictError, NotFoundError, RuleViolationError, ValidationAppError
from app.core.settings_store import load_params
from app.core.time import format_local_hm, local_midnight_utc, to_local, utcnow
from app.events import journal
from app.events.models import Event
from app.events.schemas import (
    OnBoardItemOut,
    OnBoardSettleIn,
    OnBoardSettleOut,
    TruckRepairedIn,
    TruckRepairedOut,
)
from app.planning import mapping
from app.planning.domain import CompartmentD, Params, TruckD
from app.planning.violations import rules
from app.referentials.models import Depot, Product, Truck, TruckCompartment
from app.stock import service as stock

VOLUME_EPSILON_L = 0.5
OUTCOME_LABELS = {
    OnBoardOutcome.RETURN: "retour en cuve",
    OnBoardOutcome.TRANSFER: "transbordement",
    OnBoardOutcome.LOSS: "perte",
    OnBoardOutcome.KEEP: "gardé à bord",
}


# --------------------------------------------------------------------------- appels aux lots V1 et V5


async def on_board_lines(
    session: AsyncSession, at: datetime, *, truck_id: uuid.UUID | None = None
) -> list[stock.OnBoardLine]:
    """Produit en transit (lot V1). Tant que le lot V1 n'est pas livré (`NotImplementedError`), aucun."""
    try:
        return list(await stock.on_board(session, at, truck_id=truck_id))
    except NotImplementedError:
        return []


def _periods() -> ModuleType | None:
    """Module des indisponibilités datées (lot V5), s'il est présent."""
    try:
        return importlib.import_module("app.availability.periods")
    except ModuleNotFoundError:
        return None


async def open_truck_unavailability(
    session: AsyncSession, truck_id: uuid.UUID, start: datetime, reason: str, event_id: uuid.UUID | None
) -> bool:
    """RP-06 : le camion est indisponible à partir de `start`, sans fin (jusqu'à sa remise en service).
    Renvoie False si le lot V5 n'est pas encore intégré (seule la marque du jour est alors posée)."""
    periods = _periods()
    if periods is None:
        return False
    await periods.open_period(session, "truck", truck_id, start, reason, event_id)
    return True


async def close_truck_unavailability(session: AsyncSession, truck_id: uuid.UUID, end: datetime) -> bool:
    periods = _periods()
    if periods is None:
        return False
    await periods.close_period(session, "truck", truck_id, end)
    return True


# --------------------------------------------------------------------------- présentation


@dataclass
class Labels:
    plates: dict[uuid.UUID, str]
    positions: dict[uuid.UUID, int]
    products: dict[uuid.UUID, str]

    def item(self, line: stock.OnBoardLine, **extra: Any) -> OnBoardItemOut:
        return OnBoardItemOut(
            truck_id=line.truck_id,
            truck_plate=self.plates.get(line.truck_id),
            compartment_id=line.compartment_id,
            compartment_position=self.positions.get(line.compartment_id),
            product_id=line.product_id,
            product_code=self.products.get(line.product_id),
            origin_depot_id=line.origin_depot_id,
            volume_l=float(line.volume_l),
            since=line.since,
            trip_id=line.trip_id,
            unsettled=line.unsettled,
            **extra,
        )

    def describe(self, lines: list[stock.OnBoardLine]) -> str:
        """« 8 000 L de GASOIL (compartiment 1), 6 000 L de SUPER (compartiment 2) »."""
        return ", ".join(
            f"{journal.fmt_l(line.volume_l)} de {self.products.get(line.product_id, '?')} "
            f"(compartiment {self.positions.get(line.compartment_id, '?')})"
            for line in sorted(lines, key=lambda x: self.positions.get(x.compartment_id, 0))
        )


async def labels(session: AsyncSession, lines: list[stock.OnBoardLine], extra_trucks=()) -> Labels:
    truck_ids = {line.truck_id for line in lines} | set(extra_trucks)
    product_ids = {line.product_id for line in lines}
    plates: dict[uuid.UUID, str] = {}
    positions: dict[uuid.UUID, int] = {}
    if truck_ids:
        plates = dict(
            (await session.execute(select(Truck.id, Truck.plate).where(Truck.id.in_(truck_ids)))).all()
        )
        positions = dict(
            (
                await session.execute(
                    select(TruckCompartment.id, TruckCompartment.position).where(
                        TruckCompartment.truck_id.in_(truck_ids)
                    )
                )
            ).all()
        )
    products = {}
    if product_ids:
        products = dict(
            (await session.execute(select(Product.id, Product.code).where(Product.id.in_(product_ids)))).all()
        )
    return Labels(plates=plates, positions=positions, products=products)


def total_l(lines: list[stock.OnBoardLine]) -> float:
    return float(sum((line.volume_l for line in lines), Decimal(0)))


# --------------------------------------------------------------------------- compartiments (RM-05/06/07)


@dataclass
class Matching:
    mapping: dict[uuid.UUID, uuid.UUID]  # compartiment source → compartiment cible
    rejected: list[tuple[stock.OnBoardLine, str, str]]  # (ligne, rule_code, message)


def _occupancy(lines: list[stock.OnBoardLine]) -> dict[str, tuple[str, float]]:
    out: dict[str, tuple[str, float]] = {}
    for line in lines:
        product, volume = out.get(str(line.compartment_id), (str(line.product_id), 0.0))
        out[str(line.compartment_id)] = (product, volume + float(line.volume_l))
    return out


def _refusal(compartment: CompartmentD, product_id: str, volume: float, current, params: Params):
    """Règle qui refuse ce chargement (prédicats de `rules.py`)."""
    current_product, loaded = current if current else (None, 0.0)
    if not compartment.accepts(product_id):
        return "RM-07", f"le compartiment {compartment.position} n'accepte pas ce produit"
    if not rules.compartment_accepts_product(compartment, product_id, current_product):
        return "RM-06", f"le compartiment {compartment.position} contient déjà un autre produit"
    if not rules.compartment_accepts_volume(compartment, volume, params, loaded):
        usable = rules.compartment_usable_capacity_l(compartment, params) - loaded
        return "RM-05", (
            f"le compartiment {compartment.position} ne peut recevoir que {journal.fmt_l(max(usable, 0))}"
        )
    return None


def match_compartments(
    lines: list[stock.OnBoardLine],
    target: TruckD,
    target_on_board: list[stock.OnBoardLine],
    params: Params,
    explicit: dict[uuid.UUID, uuid.UUID] | None = None,
    positions: dict[uuid.UUID, int] | None = None,
) -> Matching:
    """Correspondance compartiment → compartiment pour un transbordement (RP-02, RS-11).

    Avec `explicit`, chaque couple est contrôlé ; sinon, chaque compartiment source va dans le plus petit
    compartiment cible compatible (RM-05 capacité utile, RM-06 mono-produit, RM-07 produits autorisés),
    en tenant compte de ce que le camion cible a déjà à bord. Un compartiment sans cible compatible
    est rejeté (il reste sur le camion d'origine)."""
    by_id = {c.id: c for c in target.compartments}
    occupancy = _occupancy(target_on_board)
    positions = positions or {}
    result = Matching(mapping={}, rejected=[])

    def load(compartment_id: str, product_id: str, volume: float) -> None:
        _, loaded = occupancy.get(compartment_id, (product_id, 0.0))
        occupancy[compartment_id] = (product_id, loaded + volume)

    for line in sorted(lines, key=lambda x: (-float(x.volume_l), positions.get(x.compartment_id, 0))):
        product_id, volume = str(line.product_id), float(line.volume_l)
        if explicit is not None:
            wanted = explicit.get(line.compartment_id)
            if wanted is None:
                continue
            compartment = by_id.get(str(wanted))
            if compartment is None:
                raise ValidationAppError(
                    "Correspondance de compartiments invalide : compartiment cible inconnu sur ce camion.",
                    details=[{"field": "compartment_map", "message": str(wanted)}],
                )
            refusal = _refusal(compartment, product_id, volume, occupancy.get(compartment.id), params)
            if refusal is None:
                result.mapping[line.compartment_id] = uuid.UUID(compartment.id)
                load(compartment.id, product_id, volume)
            else:
                result.rejected.append((line, *refusal))
            continue
        fitting = [
            c
            for c in target.compartments
            if _refusal(c, product_id, volume, occupancy.get(c.id), params) is None
        ]
        if not fitting:
            reasons = [
                _refusal(c, product_id, volume, occupancy.get(c.id), params) for c in target.compartments
            ]
            code = next(
                (r[0] for r in reasons if r and r[0] == "RM-05"), reasons[0][0] if reasons else "RM-05"
            )
            result.rejected.append(
                (line, code, f"aucun compartiment du camion {target.plate} ne peut recevoir ce produit")
            )
            continue
        # Plus petit compartiment suffisant ; à égalité, celui qui porte déjà ce produit.
        best = min(
            fitting,
            key=lambda c: (occupancy.get(c.id, (None, 0.0))[0] != product_id, c.capacity_l, c.position),
        )
        result.mapping[line.compartment_id] = uuid.UUID(best.id)
        load(best.id, product_id, volume)
    return result


def rejection_details(matching: Matching, lab: Labels) -> list[dict[str, Any]]:
    return [
        {
            "rule_code": code,
            "severity": Severity.BLOCKING.value,
            "message": (
                f"{journal.fmt_l(line.volume_l)} de {lab.products.get(line.product_id, '?')} "
                f"(compartiment {lab.positions.get(line.compartment_id, '?')}) : {message}."
            ),
            "compartment_id": str(line.compartment_id),
        }
        for line, code, message in matching.rejected
    ]


# --------------------------------------------------------------------------- journal


def log_truck_event(
    session: AsyncSession,
    event_type: EventType,
    occurred: datetime,
    tz_name: str,
    payload: dict[str, Any],
    *,
    trip_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
) -> Event:
    """Événement sans plan (remise en service, issue du produit à bord) : journal du jour local."""
    event = Event(
        day=to_local(occurred, tz_name).date(),
        plan_id=plan_id,
        trip_id=trip_id,
        type=event_type,
        payload=payload,
        occurred_at=occurred,
        actor_id=current_user_id.get(),
    )
    session.add(event)
    return event


# --------------------------------------------------------------------------- remise en service (RP-06)


async def _truck(session: AsyncSession, truck_id: uuid.UUID, what: str = "Camion") -> Truck:
    truck = await session.get(Truck, truck_id)
    if truck is None or truck.deleted_at is not None:
        raise NotFoundError(f"{what} introuvable.", details=[{"truck_id": str(truck_id)}])
    return truck


async def open_breakdown(session: AsyncSession, truck_id: uuid.UUID) -> Event | None:
    """Dernière panne du camion qui l'a rendu indisponible (RP-01, RP-02, RP-04) et qui n'a pas encore
    été suivie d'une remise en service. Une panne réparée sur place (RP-03) ne rend pas indisponible."""
    rows = (
        (
            await session.execute(
                select(Event)
                .where(Event.type.in_((EventType.TRUCK_BREAKDOWN, EventType.TRUCK_REPAIRED)))
                .where(Event.payload["broken_truck_id"].astext == str(truck_id))
                .order_by(Event.occurred_at.desc(), Event.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    for event in rows:
        if event.type == EventType.TRUCK_REPAIRED:
            return None
        if (event.payload or {}).get("option", BreakdownOption.RELOAD_AT_DEPOT.value) != (
            BreakdownOption.REPAIR_ON_SITE.value
        ):
            return event
    return None


async def truck_repaired(
    session: AsyncSession, truck_id: uuid.UUID, payload: TruckRepairedIn
) -> TruckRepairedOut:
    """RP-06 : remise en service déclarée. Referme l'indisponibilité ouverte à la panne (lot V5) et lève
    la marque du jour de la remise en service si elle venait de la panne."""
    occurred = payload.occurred_at or utcnow()
    truck = await _truck(session, truck_id)
    breakdown = await open_breakdown(session, truck.id)
    if breakdown is None:
        raise ConflictError(
            f"Le camion {truck.plate} n'est pas en panne : aucune panne en attente de remise en service.",
            code="truck_not_broken",
        )
    if occurred < breakdown.occurred_at:
        raise ValidationAppError(
            "La remise en service ne peut pas précéder la panne.",
            details=[{"field": "occurred_at", "message": "Antérieure à la panne déclarée."}],
        )
    params = await load_params(session)
    tz_name = params.timezone
    closed = await close_truck_unavailability(session, truck.id, occurred)
    hm = format_local_hm(occurred, tz_name)
    day = to_local(occurred, tz_name).date()
    mark = (
        await session.execute(
            select(DailyResourceStatus).where(
                DailyResourceStatus.day == day, DailyResourceStatus.truck_id == truck.id
            )
        )
    ).scalar_one_or_none()
    if mark is not None and not mark.available and (mark.reason or "").startswith("Panne"):
        mark.available, mark.reason = True, f"Remis en service à {hm}"
    since_local = to_local(breakdown.occurred_at, tz_name)
    summary = (
        f"Camion {truck.plate} remis en service le {to_local(occurred, tz_name):%d/%m} à {hm} "
        f"(en panne depuis le {since_local:%d/%m} à {since_local:%H:%M}) : de nouveau affectable."
    )
    note = payload.comment.strip() if payload.comment and payload.comment.strip() else None
    event = log_truck_event(
        session,
        EventType.TRUCK_REPAIRED,
        occurred,
        tz_name,
        {
            "action": "truck_repaired",
            "summary": summary + (f" {note}" if note else ""),
            "comment": note,
            "broken_truck_id": str(truck.id),
            "truck_plate": truck.plate,
            "breakdown_event_id": str(breakdown.id),
            "broken_since": breakdown.occurred_at.isoformat(),
            "period_closed": closed,
            "related_trip_ids": (breakdown.payload or {}).get("related_trip_ids", []),
        },
    )
    await session.flush()
    return TruckRepairedOut(
        event=(await journal.events_out(session, [event]))[0],
        truck_id=truck.id,
        truck_plate=truck.plate,
        repaired_at=occurred,
        broken_since=breakdown.occurred_at,
        period_closed=closed,
    )


# --------------------------------------------------------------------------- issue du produit à bord (RS-11)


async def settle(session: AsyncSession, truck_id: uuid.UUID, payload: OnBoardSettleIn) -> OnBoardSettleOut:
    occurred = payload.occurred_at or utcnow()
    truck = await _truck(session, truck_id)
    outcome = payload.outcome
    reason = payload.reason.strip() if payload.reason and payload.reason.strip() else None
    if outcome == OnBoardOutcome.RETURN and payload.depot_id is None:
        raise ValidationAppError(
            "Retour en cuve : indiquez le dépôt qui reçoit le produit.",
            details=[{"field": "depot_id", "message": "Obligatoire pour un retour en cuve."}],
        )
    if outcome == OnBoardOutcome.TRANSFER and payload.to_truck_id is None:
        raise ValidationAppError(
            "Transbordement : indiquez le camion qui reçoit le produit.",
            details=[{"field": "to_truck_id", "message": "Obligatoire pour un transbordement."}],
        )
    if outcome == OnBoardOutcome.TRANSFER and payload.to_truck_id == truck.id:
        raise ValidationAppError(
            "Transbordement : le camion qui reçoit doit être différent.",
            details=[{"field": "to_truck_id", "message": "Camion identique."}],
        )
    if outcome == OnBoardOutcome.LOSS and reason is None:
        raise ValidationAppError(
            "Perte : le motif est obligatoire.",
            details=[{"field": "reason", "message": "Motif obligatoire."}],
        )

    lines = await on_board_lines(session, occurred, truck_id=truck.id)
    if payload.compartment_ids is not None:
        unknown = set(payload.compartment_ids) - {line.compartment_id for line in lines}
        if unknown:
            raise ValidationAppError(
                "Ces compartiments ne contiennent pas de produit à bord.",
                details=[{"field": "compartment_ids", "message": str(c)} for c in sorted(unknown, key=str)],
            )
        lines = [line for line in lines if line.compartment_id in set(payload.compartment_ids)]
    if not lines:
        raise ConflictError(
            f"Le camion {truck.plate} n'a pas de produit à bord à solder.", code="nothing_on_board"
        )

    params = await load_params(session)
    depot = None
    if outcome == OnBoardOutcome.RETURN:
        depot = await session.get(Depot, payload.depot_id)
        if depot is None or depot.deleted_at is not None:
            raise NotFoundError("Dépôt introuvable.", details=[{"depot_id": str(payload.depot_id)}])
    target = None
    to_compartments: dict[uuid.UUID, uuid.UUID] | None = None
    lab = await labels(session, lines, [payload.to_truck_id] if payload.to_truck_id else [])
    if outcome == OnBoardOutcome.TRANSFER:
        target = await _truck(session, payload.to_truck_id, "Camion receveur")
        if payload.to_compartments is not None:
            unknown = set(payload.to_compartments) - {line.compartment_id for line in lines}
            if unknown:
                raise ValidationAppError(
                    "Correspondance de compartiments invalide : compartiment source sans produit à bord.",
                    details=[
                        {"field": "to_compartments", "message": str(c)} for c in sorted(unknown, key=str)
                    ],
                )
        matching = match_compartments(
            lines,
            mapping.truck_to_domain(target),
            await on_board_lines(session, occurred, truck_id=target.id),
            params,
            payload.to_compartments,
            lab.positions,
        )
        missing = [line for line in lines if line.compartment_id not in matching.mapping]
        if matching.rejected or missing:
            details = rejection_details(matching, lab) + [
                {
                    "rule_code": None,
                    "severity": Severity.BLOCKING.value,
                    "message": (
                        f"Compartiment {lab.positions.get(line.compartment_id, '?')} : aucune cible indiquée."
                    ),
                    "compartment_id": str(line.compartment_id),
                }
                for line in missing
                if not any(r[0] is line for r in matching.rejected)
            ]
            raise RuleViolationError(
                f"Transbordement impossible vers le camion {target.plate} : compartiments incompatibles "
                "(RM-05, RM-06, RM-07).",
                details,
            )
        to_compartments = matching.mapping

    described = lab.describe(lines)
    if outcome == OnBoardOutcome.RETURN:
        what = f"retour en cuve au dépôt {depot.code}"
    elif outcome == OnBoardOutcome.TRANSFER:
        what = f"transbordé sur le camion {target.plate}"
    elif outcome == OnBoardOutcome.LOSS:
        what = f"déclaré perdu ({reason})"
    else:
        what = "gardé à bord, à livrer par une prochaine tournée"
    summary = f"Produit à bord du camion {truck.plate} : {described} — {what}."
    items = [
        lab.item(
            line,
            to_truck_id=target.id if target else None,
            to_compartment_id=to_compartments.get(line.compartment_id) if to_compartments else None,
            fate=OUTCOME_LABELS[outcome],
        )
        for line in lines
    ]
    base_payload = {
        "action": "on_board_outcome",
        "summary": summary,
        "outcome": outcome.value,
        "truck_id": str(truck.id),
        "truck_plate": truck.plate,
        "depot_id": str(depot.id) if depot else None,
        "depot_code": depot.code if depot else None,
        "to_truck_id": str(target.id) if target else None,
        "to_truck_plate": target.plate if target else None,
        "reason": reason,
        "volume_l": total_l(lines),
        "lines": [item.model_dump(mode="json") for item in items],
        "related_trip_ids": sorted({str(line.trip_id) for line in lines if line.trip_id}),
    }
    trip_id = next((line.trip_id for line in lines if line.trip_id), None)
    event = log_truck_event(session, EventType.ON_BOARD_OUTCOME, occurred, params.timezone, base_payload)
    await session.flush()
    if trip_id is not None:
        event.trip_id = trip_id
    movement_ids = await stock.settle_on_board(
        session,
        truck.id,
        outcome,
        occurred,
        compartment_ids=[line.compartment_id for line in lines]
        if payload.compartment_ids is not None
        else None,
        depot_id=depot.id if depot else None,
        to_truck_id=target.id if target else None,
        to_compartments=to_compartments,
        reason=reason,
        event_id=event.id,
    )
    event.payload = {**base_payload, "movement_ids": [str(m) for m in movement_ids]}
    await session.flush()
    return OnBoardSettleOut(
        event=(await journal.events_out(session, [event]))[0],
        truck_id=truck.id,
        outcome=outcome,
        movement_ids=list(movement_ids),
        settled=items,
    )


# --------------------------------------------------------------------------- alerte RS-12


async def unsettled_alerts(session: AsyncSession, day: date) -> list[dict[str, Any]]:
    """Alertes « produit à bord non soldé » (RS-12) du jour `day` : une par camion, tant que l'issue n'est
    pas choisie, y compris les jours suivants. Jour passé : état à la fin de ce jour ; sinon maintenant."""
    params = await load_params(session)
    now = utcnow()
    end_of_day = local_midnight_utc(day + timedelta(days=1), params.timezone)
    at = min(now, end_of_day)
    lines = [line for line in await on_board_lines(session, at) if line.unsettled]
    if not lines:
        return []
    lab = await labels(session, lines)
    by_truck: dict[uuid.UUID, list[stock.OnBoardLine]] = {}
    for line in lines:
        by_truck.setdefault(line.truck_id, []).append(line)
    alerts = []
    for truck_id, group in sorted(by_truck.items(), key=lambda kv: lab.plates.get(kv[0], "")):
        since = min(line.since for line in group)
        local = to_local(since, params.timezone)
        plate = lab.plates.get(truck_id, "?")
        alerts.append(
            {
                "source": "stock",
                "severity": Severity.WARNING,
                "code": "on_board_unsettled",
                "message": (
                    f"Produit à bord non soldé : camion {plate}, {lab.describe(group)}, chargé le "
                    f"{local:%d/%m} à {local:%H:%M}. Choisir son issue : retour en cuve, transbordement, "
                    "perte ou garder à bord."
                ),
                "plan_id": None,
                "trip_id": next((line.trip_id for line in group if line.trip_id), None),
                "trip_seq": None,
                "event_id": None,
                "event_type": None,
                "occurred_at": since,
                "payload": {
                    "truck_id": str(truck_id),
                    "truck_plate": plate,
                    "volume_l": total_l(group),
                    "lines": [lab.item(line).model_dump(mode="json") for line in group],
                },
            }
        )
    return alerts
