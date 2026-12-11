"""Doublures pour les tests du lot V4 (pannes). Après intégration : le produit à bord (lot V1) reste une
doublure en mémoire, commode pour poser une situation ; les indisponibilités (lot V5) sont espionnées
mais réelles ; horaires (lot V3) et règles (lot V2) sont les vrais modules."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.enums import OnBoardOutcome
from app.planning import timing
from app.planning.violations import rules
from app.stock import service as stock_service
from app.stock.service import OnBoardLine


@dataclass
class FakeStock:
    """Produit en transit en mémoire ; `settle_on_board` déplace ou retire les lignes."""

    lines: list[OnBoardLine] = field(default_factory=list)
    settled: list[dict] = field(default_factory=list)

    def put(
        self,
        truck_id,
        compartment_id,
        product_id,
        volume_l,
        *,
        depot_id=None,
        since=None,
        trip_id=None,
        unsettled=False,
    ) -> OnBoardLine:
        line = OnBoardLine(
            truck_id=truck_id,
            compartment_id=compartment_id,
            product_id=product_id,
            origin_depot_id=depot_id or uuid.uuid4(),
            volume_l=Decimal(str(volume_l)),
            since=since or datetime(2027, 1, 12, 6, 0, tzinfo=UTC),
            trip_id=trip_id,
            unsettled=unsettled,
        )
        self.lines.append(line)
        return line

    async def on_board(self, session, at, *, truck_id=None):
        return [line for line in self.lines if truck_id is None or line.truck_id == truck_id]

    async def settle_on_board(
        self,
        session,
        truck_id,
        outcome,
        occurred_at,
        *,
        compartment_ids=None,
        depot_id=None,
        to_truck_id=None,
        to_compartments=None,
        reason=None,
        event_id=None,
    ):
        self.settled.append(
            {
                "truck_id": truck_id,
                "outcome": OnBoardOutcome(outcome),
                "occurred_at": occurred_at,
                "compartment_ids": compartment_ids,
                "depot_id": depot_id,
                "to_truck_id": to_truck_id,
                "to_compartments": to_compartments,
                "reason": reason,
                "event_id": event_id,
            }
        )
        if outcome == OnBoardOutcome.LOSS and not reason:
            raise AssertionError("perte sans motif")
        affected = [
            line
            for line in self.lines
            if line.truck_id == truck_id
            and (compartment_ids is None or line.compartment_id in compartment_ids)
        ]
        ids = []
        for line in affected:
            self.lines.remove(line)
            if outcome == OnBoardOutcome.TRANSFER:
                self.lines.append(
                    replace(
                        line,
                        truck_id=to_truck_id,
                        compartment_id=to_compartments[line.compartment_id],
                        unsettled=False,
                    )
                )
            elif outcome == OnBoardOutcome.KEEP:
                self.lines.append(replace(line, unsettled=False))
                continue
            ids.append(uuid.uuid4())
        return ids


@pytest.fixture
def stock_v1(monkeypatch) -> FakeStock:
    fake = FakeStock()
    monkeypatch.setattr(stock_service, "on_board", fake.on_board)
    monkeypatch.setattr(stock_service, "settle_on_board", fake.settle_on_board)
    return fake


@dataclass
class FakePeriods:
    opened: list[tuple] = field(default_factory=list)
    closed: list[tuple] = field(default_factory=list)


@pytest.fixture
def periods_v5(monkeypatch) -> FakePeriods:
    """Espion des indisponibilités datées (lot V5) : note les appels et laisse agir le vrai module."""
    from app.availability import periods

    fake = FakePeriods()
    real_open, real_close = periods.open_period, periods.close_period

    async def open_period(session, resource, resource_id, start, reason, event_id=None, **kw):
        fake.opened.append((resource, resource_id, start, reason, event_id))
        return await real_open(session, resource, resource_id, start, reason, event_id, **kw)

    async def close_period(session, resource, resource_id, end):
        fake.closed.append((resource, resource_id, end))
        return await real_close(session, resource, resource_id, end)

    monkeypatch.setattr(periods, "open_period", open_period)
    monkeypatch.setattr(periods, "close_period", close_period)
    return fake


@pytest.fixture
def timing_v3():
    """Horaires hors dépôt : le vrai `timing.schedule_trip` (lot V3, intégré) fait foi."""
    return timing.schedule_trip


@pytest.fixture
def rules_v2():
    """RM-05/06/07 V2 : le vrai `rules.check_plan` (lot V2, intégré) compte déjà `on_board`."""
    return rules.check_plan
