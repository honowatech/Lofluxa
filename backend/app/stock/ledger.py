"""Rejeu chronologique du registre des mouvements (lot V1) — calcul pur, sans base de données.

Les trois stocks (addendum V2, §1) se déduisent du registre en rejouant, dans l'ordre (`occurred_at`, `seq`),
les mouvements réalisés (`done`) :

- **déplaçable** par (dépôt, produit) : fixé par chaque inventaire (RS-01), − chargements, + réceptions
  réalisées (RS-03) et retours en cuve ; l'écart d'un inventaire = valeur saisie − déplaçable calculé juste
  avant (RS-02), aucun écart au premier inventaire ;
- **en transit** par compartiment : des « lots » (produit, dépôt d'origine, volume) ; un prélèvement
  (livraison, retour, transbordement, perte) consomme les lots dans l'ordre d'arrivée (premier entré,
  premier sorti) ; un transbordement déplace les lots sans changer leur dépôt d'origine ;
- les totaux nécessaires à la conservation RS-06.

Un mouvement annulé (`cancelled`, RS-05) ne compte jamais : l'annulation corrige une erreur, elle vaut depuis
l'origine. Les mouvements `adjustment` n'ont pas d'effet propre. Les réceptions prévues (`planned`) ne
comptent que dans les projections (RS-03, RS-07), pas ici.

Un prélèvement supérieur au transit disponible est consigné dans `shortfalls` (le registre le refuse à
l'écriture ; le rejeu, lui, ne lève jamais) : les totaux comptent le volume du mouvement, si bien qu'un tel
prélèvement apparaît aussi comme un écart à la conservation RS-06.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.core.enums import StockMovementKind as K
from app.core.enums import StockMovementStatus

ZERO = Decimal(0)
_INF_SEQ = 1 << 62  # un mouvement pas encore écrit passe après ceux de même heure


@dataclass(slots=True)
class Lot:
    """Produit en transit dans un compartiment, d'une même origine."""

    product_id: uuid.UUID
    origin_depot_id: uuid.UUID | None
    volume_l: Decimal
    since: datetime  # chargement d'origine
    trip_id: uuid.UUID | None  # dernière tournée qui l'a porté
    assigned_at: datetime  # moment où cette tournée l'a pris en charge


@dataclass(slots=True)
class DepotState:
    movable_l: Decimal = ZERO  # déplaçable calculé (base 0 avant le premier inventaire)
    counted: bool = False
    last_count_at: datetime | None = None
    last_count_variance_l: Decimal | None = None
    in_transit_l: Decimal = ZERO  # rempli par `Ledger.depot_view`


@dataclass(slots=True)
class Shortfall:
    movement_id: Any
    missing_l: Decimal


@dataclass
class Ledger:
    depots: dict[tuple[uuid.UUID, uuid.UUID], DepotState] = field(
        default_factory=lambda: defaultdict(DepotState)
    )
    lots: dict[tuple[uuid.UUID, uuid.UUID], list[Lot]] = field(default_factory=lambda: defaultdict(list))
    # Par produit : Σ inventaires initiaux (+ écarts implicites, voir `apply`), Σ écarts, Σ réceptions, etc.
    initial: dict[uuid.UUID, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    variances: dict[uuid.UUID, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    receipts: dict[uuid.UUID, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    deliveries: dict[uuid.UUID, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    losses: dict[uuid.UUID, Decimal] = field(default_factory=lambda: defaultdict(lambda: ZERO))
    shortfalls: list[Shortfall] = field(default_factory=list)
    # Écart recalculé de chaque inventaire rejoué (id du mouvement → écart ; None au premier).
    count_variances: dict[Any, Decimal | None] = field(default_factory=dict)
    # Origine principale (premier lot consommé) de chaque prélèvement rejoué.
    removal_origins: dict[Any, uuid.UUID | None] = field(default_factory=dict)

    # ── Rejeu ────────────────────────────────────────────────────────────────

    def apply(self, m: Any) -> None:
        if m.status != StockMovementStatus.DONE:
            return
        kind, product, volume = K(m.kind), m.product_id, Decimal(m.volume_l)
        if kind == K.COUNT:
            state = self.depots[(m.depot_id, product)]
            before = state.movable_l
            if state.counted:
                variance = volume - before
                self.variances[product] += variance
                self.count_variances[m.id] = variance
            else:
                # Premier inventaire : pas d'écart (RS-02). Pour RS-06, la valeur initiale est comptée nette
                # de ce qui a pu bouger avant lui dans ce dépôt (cas d'un registre commencé sans inventaire).
                self.initial[product] += volume - before
                self.count_variances[m.id] = None
            state.movable_l, state.counted = volume, True
            state.last_count_at = m.occurred_at
            # Écart affiché : celui enregistré avec l'inventaire (RS-02) ; le recalcul sert à RS-06.
            state.last_count_variance_l = getattr(m, "variance_l", self.count_variances[m.id])
        elif kind == K.RECEIPT:
            self.depots[(m.depot_id, product)].movable_l += volume
            self.receipts[product] += volume
        elif kind == K.LOADING:
            self.depots[(m.depot_id, product)].movable_l -= volume
            self._add(
                (m.truck_id, m.compartment_id),
                Lot(product, m.depot_id, volume, m.occurred_at, m.trip_id, m.occurred_at),
            )
            self._assign_truck(m.truck_id, m.trip_id, m.occurred_at)
        elif kind == K.DELIVERY:
            self._take(m, volume)
            self.deliveries[product] += volume
            self._assign_truck(m.truck_id, m.trip_id, m.occurred_at)
        elif kind == K.RETURN:
            self._take(m, volume)
            self.depots[(m.depot_id, product)].movable_l += volume
        elif kind == K.LOSS:
            self._take(m, volume)
            self.losses[product] += volume
        elif kind == K.TRANSFER:
            refs = getattr(m, "refs", None) or {}
            to_trip = refs.get("to_trip_id")
            to_trip_id = uuid.UUID(to_trip) if to_trip else None
            for lot in self._take(m, volume):
                lot.trip_id, lot.assigned_at = to_trip_id, m.occurred_at
                self._add((m.to_truck_id, m.to_compartment_id), lot)
        # ADJUSTMENT : aucun effet propre (le mouvement annulé est exclu du rejeu).

    def _add(self, key: tuple[uuid.UUID, uuid.UUID], lot: Lot) -> None:
        for existing in self.lots[key]:
            if existing.product_id == lot.product_id and existing.origin_depot_id == lot.origin_depot_id:
                existing.volume_l += lot.volume_l
                existing.since = min(existing.since, lot.since)
                existing.trip_id, existing.assigned_at = lot.trip_id, lot.assigned_at
                return
        self.lots[key].append(lot)

    def _take(self, m: Any, volume: Decimal) -> list[Lot]:
        """Prélève `volume` du compartiment, lots les plus anciens d'abord."""
        key = (m.truck_id, m.compartment_id)
        remaining, taken = volume, []
        for lot in list(self.lots.get(key, [])):
            if remaining <= 0:
                break
            if lot.product_id != m.product_id:
                continue
            part = min(lot.volume_l, remaining)
            taken.append(
                Lot(lot.product_id, lot.origin_depot_id, part, lot.since, lot.trip_id, lot.assigned_at)
            )
            lot.volume_l -= part
            remaining -= part
            if lot.volume_l <= 0:
                self.lots[key].remove(lot)
        if remaining > 0:
            self.shortfalls.append(Shortfall(m.id, remaining))
        self.removal_origins[m.id] = taken[0].origin_depot_id if taken else None
        return taken

    def _assign_truck(self, truck_id: uuid.UUID, trip_id: uuid.UUID | None, at: datetime) -> None:
        """Une tournée qui charge ou livre avec ce camion prend en charge tout son produit à bord."""
        if trip_id is None:
            return
        for (truck, _), lots in self.lots.items():
            if truck == truck_id:
                for lot in lots:
                    lot.trip_id, lot.assigned_at = trip_id, at

    # ── Lecture ──────────────────────────────────────────────────────────────

    def compartment_content(self, truck_id: uuid.UUID, compartment_id: uuid.UUID) -> list[Lot]:
        return [lot for lot in self.lots.get((truck_id, compartment_id), []) if lot.volume_l > 0]

    def in_transit_by_origin(self) -> dict[tuple[uuid.UUID | None, uuid.UUID], Decimal]:
        """Σ en transit par (dépôt d'origine, produit)."""
        totals: dict[tuple[uuid.UUID | None, uuid.UUID], Decimal] = defaultdict(lambda: ZERO)
        for lots in self.lots.values():
            for lot in lots:
                totals[(lot.origin_depot_id, lot.product_id)] += lot.volume_l
        return totals

    def conservation_gap(self, product_id: uuid.UUID) -> Decimal:
        """RS-06 : Σ inventaires initiaux + Σ réceptions + Σ écarts − Σ livraisons − Σ pertes
        − (Σ déplaçable + Σ en transit)."""
        left = (
            self.initial[product_id]
            + self.receipts[product_id]
            + self.variances[product_id]
            - self.deliveries[product_id]
            - self.losses[product_id]
        )
        movable = sum((s.movable_l for (_, p), s in self.depots.items() if p == product_id), ZERO)
        transit = sum(
            (lot.volume_l for lots in self.lots.values() for lot in lots if lot.product_id == product_id),
            ZERO,
        )
        return left - movable - transit


def sort_key(m: Any) -> tuple[datetime, int]:
    seq = getattr(m, "seq", None)
    return (m.occurred_at, _INF_SEQ if seq is None else seq)


def replay(movements: Iterable[Any], *, until: datetime | None = None) -> Ledger:
    """Rejoue les mouvements (réalisés, non annulés) d'occurrence ≤ `until` (tous si None)."""
    ledger = Ledger()
    for m in sorted(movements, key=sort_key):
        if until is not None and m.occurred_at > until:
            break
        ledger.apply(m)
    return ledger
