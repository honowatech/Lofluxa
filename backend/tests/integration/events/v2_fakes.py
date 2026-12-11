"""Doublures des lots V1 (stock), V3 (horaires hors dépôt) et V5 (indisponibilités datées) pour les tests
du lot V4 (pannes), selon les signatures de `docs/CONTRATS.md` §9. À retirer à l'intégration : les vrais
modules prennent alors le relais (les tests restent valables tant que les contrats tiennent)."""

from __future__ import annotations

import copy
import sys
import types
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.enums import OnBoardOutcome
from app.core.geo import haversine_m
from app.planning import timing
from app.planning.domain import Matrix, PlanningProblem, TripD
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
    fake = FakePeriods()
    module = types.ModuleType("app.availability.periods")

    async def open_period(session, resource, resource_id, start, reason, event_id):
        fake.opened.append((resource, resource_id, start, reason, event_id))

    async def close_period(session, resource, resource_id, end):
        fake.closed.append((resource, resource_id, end))

    module.open_period = open_period
    module.close_period = close_period
    monkeypatch.setitem(sys.modules, "app.availability.periods", module)
    return fake


@pytest.fixture
def timing_v3(monkeypatch):
    """Horaires d'une tournée hors dépôt (CONTRATS §9.1) : `start_s` = arrivée au point de départ ;
    `depart_s` = `start_s` (+ `transfer_time_min` si du produit est à bord sans chargement au dépôt) ;
    trajet du point de départ au premier arrêt : haversine × coefficient, vitesse moyenne paramétrée."""
    original = timing.schedule_trip

    def schedule_trip(trip: TripD, problem: PlanningProblem, matrix: Matrix, *, start_s: int | None = None):
        if trip.start_location is None:
            return original(trip, problem, matrix, start_s=start_s)
        params = problem.params
        begin = max(trip.start_s if start_s is None else start_s, params.day_start_s)
        trip.start_s = begin
        transfer = params.transfer_time_min * 60 if (trip.on_board and not trip.loads_at_depot) else 0
        trip.depart_s = begin + transfer
        clock, total, previous = trip.depart_s, 0, None
        tolerance = params.window_tolerance_min * 60
        for index, stop in enumerate(trip.stops, start=1):
            station = problem.station(stop.station_id)
            if previous is None:
                meters = haversine_m(*trip.start_location, station.lat, station.lon) * params.haversine_factor
                leg_distance, leg_duration = int(meters), int(meters / (params.default_avg_speed_kmh / 3.6))
            else:
                leg_distance, leg_duration = (
                    matrix.distance(previous, station.id),
                    matrix.duration(previous, station.id),
                )
            stop.seq = index
            stop.distance_from_prev_m = leg_distance
            stop.arrival_s = timing.earliest_service_start(
                clock + leg_duration, timing.stop_windows(problem, stop), tolerance
            )
            stop.departure_s = stop.arrival_s + problem.unload_s(station)
            total += leg_distance
            clock, previous = stop.departure_s, station.id
        depot = problem.depot(trip.depot_id)
        if previous is not None:
            total += matrix.distance(previous, depot.id)
            clock += matrix.duration(previous, depot.id)
        trip.return_s = clock
        trip.distance_m = total
        trip.duration_s = trip.return_s - trip.depart_s
        return trip

    monkeypatch.setattr(timing, "schedule_trip", schedule_trip)
    return schedule_trip


@pytest.fixture
def rules_v2(monkeypatch):
    """RM-05/06/07 V2 (lot V2) : les compartiments comptent `loads` + `on_board` (CONTRATS §9.3)."""
    original = rules.check_plan

    def check_plan(problem, trips, unserved=None, matrix=None):
        seen = []
        for trip in trips:
            clone = copy.copy(trip)
            clone.loads = [*trip.loads, *trip.on_board]
            seen.append(clone)
        return original(problem, seen, unserved, matrix)

    monkeypatch.setattr(rules, "check_plan", check_plan)
    return check_plan
