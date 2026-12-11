#!/usr/bin/env python3
"""Enchaîneur de journées (RJ-06) : rejoue N jours consécutifs par l'API, avec des incidents.

    cd backend && uv run python ../scripts/demo/run_days.py         # scénario intégré, trois jours
    cd backend && uv run python ../scripts/demo/run_days.py ../scripts/demo/scenarios/trois_jours.yaml
    cd backend && uv run python ../scripts/demo/run_days.py --days 5 --start 2027-01-12
    cd backend && uv run python ../scripts/demo/run_days.py --json /tmp/rapport.json

Comme `run_day.py`, le script tient lieu de dispatcher, d'agent Supply et d'agent Fleet et n'appelle
que l'API, avec les comptes de démonstration (il faut un worker Celery, ou
`TOURNEO_CELERY_ALWAYS_EAGER=true` côté API, pour les calculs). Le jeu (`demo_douala` par défaut) est
chargé par `load_demo.py` le premier jour ; chaque jour suivant reçoit les commandes du jeu reconstruites
pour sa date. Une base vide est conseillée : une journée déjà déroulée ne se rejoue pas.

Déroulé d'une journée J
-----------------------
1. préparation : commandes du jour importées et confirmées, stocks du jour (couples non renseignés),
   affectations camion → chauffeur du jeu (celles d'un camion indisponible ce jour-là sont sautées) ;
2. reprise (RJ-04) : `GET /orders/to-replan?day=J` puis `POST /orders/replan` (toutes, les urgentes
   seulement, ou aucune : clé `replan` du scénario). Les commandes du jour sont importées **avant** la
   reprise : un import après la reprise mettrait à jour la commande reprise de même (jour, station,
   produit) au lieu d'en créer une (question V5-4) ;
3. incidents du matin (indisponibilités RJ-02, reports, inventaire, réception prévue) ;
4. calcul et publication du plan du jour ;
5. incidents après publication (pénurie F6.3, traitée par un report) ;
6. exécution des tournées dans l'ordre des départs, avec la panne et l'arrêt sauté éventuels ;
7. incidents du soir (produit gardé à bord, confirmation tardive d'une réception) ;
8. rapport du jour. L'invariant RS-06 (`stock.conservation_gap`, écart nul attendu pour chaque produit)
   est vérifié après chaque étape ; tant que le lot V1 (stock) n'est pas intégré, la vérification est
   sautée avec un message explicite.

Ce qui n'a pas lieu dans la journée passe aux suivantes : commandes non servies, reportées ou au reliquat
non livré (RJ-04), camion en panne jusqu'à sa remise en service (RP-06, période RJ-02), et, après
l'intégration de V1, stock et produit en transit (RJ-01).

Scénario (YAML ou JSON)
-----------------------
    fixture: demo_douala        # jeu chargé par load_demo.py
    start: 2027-01-12           # facultatif : jour du jeu par défaut
    days: 3                     # facultatif : nombre de jours (défaut : plus grand `day` de `schedule`)
    replan: all                 # all | urgent | none — reprise des commandes à replanifier chaque matin
    schedule:
      - day: 1                  # rang du jour (1 = premier jour)
        incidents:
          - {kind: postpone_orders, count: 2}
          - {kind: breakdown, option: reload_at_depot, repair_after_days: 2}
          - {kind: skip_last_stop}
      - day: 2
        incidents:
          - {kind: driver_unavailable, driver: PERMIS-CH02, days: 1, reason: Congé, period_kind: leave}
          - {kind: shortage, product: GASOIL, missing_l: 5000}

Incidents (`kind`) :

- `truck_unavailable` (matin, branché) : période RJ-02 ; `truck` = immatriculation (défaut : un camion
  du jeu), `days`, `reason`, `period_kind` (maintenance, leave, other) ;
- `driver_unavailable` (matin, branché) : idem ; `driver` = n° de permis (défaut : un chauffeur sans
  camion habituel) ;
- `postpone_orders` (matin, branché) : report (RM-15) de `count` commandes confirmées du jour, urgentes
  comprises si `urgent: true` ;
- `count_variance` (matin, crochet V1) : inventaire Supply avec un écart `variance_l` sur `product`
  (RS-02, `POST /stock/counts`) ;
- `receipt` (matin puis soir, crochet V1) : réception prévue de `volume_l` de `product` à `at` (HH:MM),
  confirmée le soir avec `late_min` minutes de retard (RS-03) ;
- `shortage` (après publication, branché) : pénurie de `missing_l` litres de `product` déclarée par
  Supply, traitée par un report (F6.3) ;
- `breakdown` (exécution) : panne après le premier arrêt ; `option` = `reload_at_depot` (RP-01, branché)
  ou `transfer_on_site`, `repair_on_site`, `loss` (RP-02 à RP-04, crochets V4, `params` : champs
  propres à l'option) ; `repair_after_days: n` : remise en service le matin du jour J + n (RP-06) ;
- `skip_last_stop` (exécution, branché) : dernier arrêt de la dernière tournée sauté (station fermée) ;
- `keep_on_board` (soir, crochet V4 + V1) : produit non livré gardé à bord la nuit (RS-11).

Crochets laissés pour l'intégration (voir aussi `docs/DEMO.md`, « Scénarios multi-jours »)
------------------------------------------------------------------------------------------
- `Capabilities` détecte les lots présents par les chemins publiés dans `/openapi.json` : un incident dont
  l'API manque est sauté et le rapport le dit (« sauté : lot V1 non intégré »).
- RP-06 : après une panne, si aucune période ouverte n'existe pour le camion (le lot V4 l'ouvrira
  lui-même par `open_period`), le script la crée par `POST /availability/periods` ; la remise en service
  passe par `POST /trucks/{id}/repaired` s'il existe, sinon par `PATCH /availability/periods/{id}`.
- RS-06 : `Hooks.conservation` reçoit l'instant de contrôle et renvoie `{code produit: écart}` ; par défaut
  le script ouvre une session sur la base de l'API (même machine) et appelle `stock.conservation_gap`.
  `NotImplementedError` (gabarit V1) → vérification sautée.
- Les options de panne RP-02 à RP-04, l'issue du produit à bord et les mouvements de stock envoient les
  corps de `docs/CONTRATS.md` §9.2 ; ils sont à vérifier une fois V1 et V4 intégrés.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import export_fixture  # noqa: E402
import load_demo  # noqa: E402
import run_day  # noqa: E402
from load_demo import DemoApi, DemoError  # noqa: E402

from app.core.enums import ImportKind  # noqa: E402
from app.core.time import local_midnight_utc  # noqa: E402
from app.planning.fixtures import load_problem  # noqa: E402

PHASES = ("preparation", "matin", "publication", "apres_publication", "execution", "soir")
INCIDENT_PHASE = {
    "truck_unavailable": "matin",
    "driver_unavailable": "matin",
    "postpone_orders": "matin",
    "count_variance": "matin",
    "receipt": "matin",
    "shortage": "apres_publication",
    "breakdown": "execution",
    "skip_last_stop": "execution",
    "keep_on_board": "soir",
}
BREAKDOWN_OPTIONS = ("reload_at_depot", "transfer_on_site", "repair_on_site", "loss")
# Champs propres à une option, à défaut de `params` dans le scénario (RP-03 : délai ; RP-04 : motif).
BREAKDOWN_DEFAULTS: dict[str, dict[str, Any]] = {
    "repair_on_site": {"repair_delay_min": 90},
    "loss": {"loss_reason": "Fuite sur la citerne (scénario multi-jours)"},
}
REPLAN_MODES = ("all", "urgent", "none")

# Scénario intégré : trois jours sur `demo_douala` — reports, panne de plusieurs jours, arrêt sauté,
# congé d'un chauffeur, inventaire avec écart, réception en retard, pénurie, produit gardé à bord ;
# conservation du stock (RS-06) vérifiée à chaque étape.
DEFAULT_SCENARIO: dict[str, Any] = {
    "fixture": "demo_douala",
    "replan": "all",
    "days": 3,
    "schedule": [
        {
            "day": 1,
            "incidents": [
                {"kind": "postpone_orders", "count": 2},
                {"kind": "breakdown", "option": "reload_at_depot", "repair_after_days": 2},
                {"kind": "skip_last_stop"},
            ],
        },
        {
            "day": 2,
            "incidents": [
                {"kind": "driver_unavailable", "days": 1, "reason": "Congé", "period_kind": "leave"},
                {"kind": "count_variance", "product": "SUPER", "variance_l": -300},
                {"kind": "receipt", "product": "GASOIL", "volume_l": 20000, "at": "14:00", "late_min": 90},
                {"kind": "shortage", "product": "GASOIL", "missing_l": 5000},
            ],
        },
        {"day": 3, "incidents": [{"kind": "keep_on_board"}]},
    ],
}


# --------------------------------------------------------------------------- scénario


def parse_scenario(raw: dict[str, Any]) -> dict[str, Any]:
    """Vérifie un scénario et complète ses valeurs par défaut. Lève `DemoError` (message en français)."""
    if not isinstance(raw, dict):
        raise DemoError("Scénario illisible : un objet (clé: valeur) est attendu à la racine.")
    scenario = {"fixture": "demo_douala", "replan": "all", "schedule": [], **copy.deepcopy(raw)}
    if scenario["fixture"] not in export_fixture.FIXTURES:
        raise DemoError(
            f"Jeu inconnu : « {scenario['fixture']} » (attendu : {', '.join(export_fixture.FIXTURES)})."
        )
    if scenario["replan"] not in REPLAN_MODES:
        raise DemoError(f"`replan` doit valoir {', '.join(REPLAN_MODES)} (reçu : « {scenario['replan']} »).")
    if scenario.get("start") and not isinstance(scenario["start"], date):
        scenario["start"] = date.fromisoformat(str(scenario["start"]))
    schedule = {}
    for entry in scenario["schedule"] or []:
        rank = int(entry.get("day", 0))
        if rank < 1:
            raise DemoError(
                f"Rang de jour invalide dans `schedule` : {entry.get('day')!r} (1 = premier jour)."
            )
        incidents = list(entry.get("incidents") or [])
        for incident in incidents:
            kind = incident.get("kind")
            if kind not in INCIDENT_PHASE:
                raise DemoError(
                    f"Jour {rank} : incident inconnu « {kind} » (attendu : {', '.join(INCIDENT_PHASE)})."
                )
            if kind == "breakdown" and incident.get("option", "reload_at_depot") not in BREAKDOWN_OPTIONS:
                raise DemoError(
                    f"Jour {rank} : option de panne inconnue « {incident.get('option')} » "
                    f"(attendu : {', '.join(BREAKDOWN_OPTIONS)})."
                )
        schedule.setdefault(rank, []).extend(incidents)
    scenario["schedule"] = schedule
    scenario["days"] = int(scenario.get("days") or max(schedule, default=1))
    if scenario["days"] < 1:
        raise DemoError("`days` doit valoir au moins 1.")
    return scenario


def read_scenario(path: Path) -> dict[str, Any]:
    """Scénario YAML (`.yaml`, `.yml`) ou JSON."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - PyYAML est installé avec les dépendances
            raise DemoError("PyYAML est absent : écrire le scénario en JSON.") from exc
        return yaml.safe_load(text)
    return json.loads(text)


# --------------------------------------------------------------------------- crochets


ConservationCheck = Callable[[datetime], Awaitable[dict[str, float]]]


async def default_conservation(at: datetime) -> dict[str, float]:
    """RS-06 sur la base de l'API (le script tourne sur la même machine que l'API) : écart de
    conservation par code produit. Lève `NotImplementedError` tant que le lot V1 n'a pas livré."""
    from sqlalchemy import select

    from app.core.db import async_session_factory
    from app.referentials.models import Product
    from app.stock import service as stock_service

    async with async_session_factory() as session:
        return await conservation_gaps(session, at, stock_service, select, Product)


async def conservation_gaps(session, at, stock_service, select, product_model) -> dict[str, float]:
    products = (
        await session.execute(select(product_model).where(product_model.deleted_at.is_(None)))
    ).scalars()
    return {p.code: float(await stock_service.conservation_gap(session, p.id, at)) for p in products}


def session_conservation(session: Any) -> ConservationCheck:
    """Contrôle RS-06 sur une session donnée (tests de bout en bout)."""
    from sqlalchemy import select

    from app.referentials.models import Product
    from app.stock import service as stock_service

    async def check(at: datetime) -> dict[str, float]:
        return await conservation_gaps(session, at, stock_service, select, Product)

    return check


@dataclass
class Hooks:
    """Points de branchement : attente d'un calcul (tâche Celery → identifiant du plan) et RS-06."""

    wait: Callable[[str], Awaitable[str]] | None = None
    conservation: ConservationCheck | None = default_conservation


@dataclass
class Capabilities:
    """Lots présents, d'après les chemins publiés par l'API (`/openapi.json`)."""

    paths: set[str] = field(default_factory=set)

    @classmethod
    async def probe(cls, api: DemoApi) -> Capabilities:
        response = await api.client.get("/openapi.json")
        return cls(set(response.json().get("paths", {})) if response.status_code == 200 else set())

    def has(self, path: str) -> bool:
        return f"/api/v1{path}" in self.paths or path in self.paths

    @property
    def stock(self) -> bool:  # lot V1
        return self.has("/stock/counts") and self.has("/stock/receipts")

    @property
    def breakdown_options(self) -> bool:  # lot V4
        return self.has("/events/breakdown-options")

    @property
    def on_board(self) -> bool:  # lots V4 + V1
        return self.has("/trucks/{truck_id}/on-board/settle") or self.has("/trucks/{id}/on-board/settle")

    @property
    def repaired(self) -> bool:  # lot V4
        return self.has("/trucks/{truck_id}/repaired") or self.has("/trucks/{id}/repaired")


# --------------------------------------------------------------------------- rapport


@dataclass
class IncidentReport:
    kind: str
    phase: str
    status: str  # "fait" | "sauté" | "sans objet"
    message: str


@dataclass
class DayReport:
    rank: int
    day: str
    orders_imported: int = 0
    to_replan: int = 0
    to_replan_urgent: int = 0
    replanned: int = 0
    replanned_ids: list[str] = field(default_factory=list)
    plan_id: str | None = None
    plan_version: int | None = None
    trips: int = 0
    trucks_used: list[str] = field(default_factory=list)
    unserved: int = 0
    delivered_l: float = 0.0
    orders_by_status: dict[str, int] = field(default_factory=dict)
    unavailable_trucks: dict[str, str] = field(default_factory=dict)  # immatriculation → motif
    unavailable_drivers: dict[str, str] = field(default_factory=dict)
    incidents: list[IncidentReport] = field(default_factory=list)
    conservation: list[str] = field(default_factory=list)  # une ligne par étape contrôlée
    conservation_ok: bool | None = None  # None : vérification sautée

    def lines(self) -> list[str]:
        out = [
            f"Jour {self.rank} — {self.day}",
            f"  commandes : {self.orders_imported} importée(s) ; à replanifier le matin : {self.to_replan} "
            f"(dont {self.to_replan_urgent} urgente(s)), {self.replanned} reprise(s)",
            f"  plan : version {self.plan_version}, {self.trips} tournée(s), "
            f"camions {', '.join(self.trucks_used)} ; {self.unserved} non servie(s) ; "
            f"{run_day._l(self.delivered_l)} livrés",
            f"  statuts des commandes du jour : {json.dumps(self.orders_by_status, ensure_ascii=False)}",
        ]
        for plate, reason in self.unavailable_trucks.items():
            out.append(f"  camion indisponible : {plate} — {reason}")
        for name, reason in self.unavailable_drivers.items():
            out.append(f"  chauffeur indisponible : {name} — {reason}")
        for incident in self.incidents:
            out.append(
                f"  incident {incident.kind} ({incident.phase}) : {incident.status} — {incident.message}"
            )
        verdict = {True: "respecté", False: "ÉCART", None: "sautée"}[self.conservation_ok]
        out.append(f"  RS-06 : {verdict}")
        out.extend(f"    {line}" for line in self.conservation)
        return out


# --------------------------------------------------------------------------- enchaîneur


class DayRunner:
    """Déroule les journées d'un scénario (voir l'en-tête du module)."""

    def __init__(self, api: DemoApi, scenario: dict[str, Any], hooks: Hooks | None = None) -> None:
        self.api = api
        self.scenario = scenario
        self.hooks = hooks or Hooks()
        self.log = api.log
        self.problem = load_problem(scenario["fixture"])
        self.start: date = scenario.get("start") or self.problem.day
        self.params = export_fixture.compute_payload(self.problem)["params"]
        self.caps = Capabilities()
        self.repairs: dict[date, list[tuple[str, str]]] = {}  # jour → [(id camion, immatriculation)]

    # ----- outils

    async def _wait(self, task_id: str) -> str:
        return await (self.hooks.wait or self.api.wait_task)(task_id)

    async def _check(self, report: DayReport, step: str, at: datetime) -> None:
        """RS-06 après une étape. Sautée proprement tant que le lot V1 n'est pas intégré."""
        if self.hooks.conservation is None:
            report.conservation.append(f"{step} : vérification désactivée")
            return
        if report.conservation and report.conservation[-1].startswith("sautée"):
            return
        try:
            gaps = await self.hooks.conservation(at)
        except NotImplementedError:
            report.conservation.append("sautée : lot V1 (stock) non intégré, `stock.conservation_gap` absent")
            return
        bad = {code: gap for code, gap in gaps.items() if abs(gap) > 0.01}
        report.conservation.append(
            f"{step} : " + ("écart nul pour chaque produit" if not bad else f"ÉCART {json.dumps(bad)}")
        )
        report.conservation_ok = (report.conservation_ok is not False) and not bad

    def _incidents(self, rank: int, phase: str) -> list[dict[str, Any]]:
        return [i for i in self.scenario["schedule"].get(rank, []) if INCIDENT_PHASE[i["kind"]] == phase]

    @staticmethod
    def _note(report: DayReport, incident: dict[str, Any], status: str, message: str) -> None:
        report.incidents.append(
            IncidentReport(incident["kind"], INCIDENT_PHASE[incident["kind"]], status, message)
        )

    # ----- étapes

    async def prepare(self, day: date, rank: int, report: DayReport) -> None:
        """Étape 1 : jeu complet le premier jour ; ensuite commandes, stocks et affectations du jour."""
        if rank == 1:
            summary = await load_demo.load_demo(self.api, self.scenario["fixture"], day=day, admin=self.admin)
            for role in ("fleet", "manager"):
                await self.api.login(role, load_demo.DEMO_USERS[role][0], load_demo.DEMO_PASSWORD)
            report.orders_imported = summary.orders_total
            return
        _, files = load_demo.fixture_files(self.scenario["fixture"], day)
        filename = export_fixture.XLSX_FILES[ImportKind.ORDERS]
        batch = await self.api.import_file(
            ImportKind.ORDERS.value, filename, files[filename], "dispatcher", day=day.isoformat()
        )
        report.orders_imported = batch["report"]["summary"]["created"]
        stocks = json.loads(files[export_fixture.STOCKS_FILE])
        await self.api.put_depot_stocks(day, stocks["items"])
        assignments = json.loads(files[export_fixture.COMPUTE_FILE])["driver_assignments"]
        trucks = await self.api.get_all("/availability/trucks", "dispatcher", day=day.isoformat())
        assignable = {t["plate"] for t in trucks if t["assignable"]}
        kept = [a for a in assignments if a["truck_plate"] in assignable]
        for skipped in (a for a in assignments if a["truck_plate"] not in assignable):
            self.log(f"   affectation du jeu sautée : {skipped['truck_plate']} indisponible ce jour-là")
        await self.api.put_driver_assignments(day, kept)
        await self.api.confirm_draft_orders(day)

    async def repair_trucks(self, day: date) -> None:
        """Remises en service prévues le matin de ce jour (RP-06)."""
        for truck_id, plate in self.repairs.pop(day, []):
            at = run_day._iso(local_midnight_utc(day))
            if self.caps.repaired:
                await self.api.call(
                    "POST", f"/trucks/{truck_id}/repaired", "dispatcher", json={"occurred_at": at}
                )
            else:
                period = await self._open_period("truck", truck_id)
                if period is not None:
                    path = f"/availability/periods/{period['id']}"
                    await self.api.call("PATCH", path, "dispatcher", json={"ends_at": at})
            self.log(f"→ {plate} remis en service le {day:%d/%m/%Y}")

    async def replan(self, day: date, report: DayReport) -> None:
        """Étape 2 (RJ-04) : reprise des commandes à replanifier des jours précédents."""
        waiting = await self.api.get_all("/orders/to-replan", "dispatcher", day=day.isoformat())
        report.to_replan = len(waiting)
        report.to_replan_urgent = sum(1 for o in waiting if o["priority"] == "urgent")
        mode = self.scenario["replan"]
        chosen = [o for o in waiting if mode == "all" or (mode == "urgent" and o["priority"] == "urgent")]
        for order in waiting:
            self.log(
                f"   à replanifier : {order['station_code']} {order['product_code']} "
                f"{run_day._l(order['remaining_l'])} — {order['reason_label']}, "
                f"depuis le {order['origin_day']} "
                f"({order['age_days']} j){' — URGENTE' if order['priority'] == 'urgent' else ''}"
            )
        if not chosen:
            return
        body = {"order_ids": [o["id"] for o in chosen], "day": day.isoformat()}
        result = (await self.api.call("POST", "/orders/replan", "dispatcher", json=body)).json()
        report.replanned = result["replanned"]
        report.replanned_ids = [r["order_id"] for r in result["results"] if r["ok"]]
        for failed in (r for r in result["results"] if not r["ok"]):
            self.log(f"   reprise refusée : {failed['order_id']} — {failed['error']['message']}")
        self.log(f"→ {result['replanned']} commande(s) reprise(s) sur le {day:%d/%m/%Y}")

    async def _open_period(self, resource: str, resource_id: str) -> dict[str, Any] | None:
        periods = await self.api.get_all(
            "/availability/periods", "dispatcher", resource=resource, id=resource_id
        )
        return next((p for p in periods if p["open"]), None)

    async def morning(self, day: date, rank: int, report: DayReport) -> None:
        """Étape 3 : indisponibilités, reports, inventaire, réception prévue."""
        for incident in self._incidents(rank, "matin"):
            kind = incident["kind"]
            if kind in {"truck_unavailable", "driver_unavailable"}:
                await self._unavailable(day, incident, report)
            elif kind == "postpone_orders":
                orders = await self.api.get_all(
                    "/orders", "dispatcher", day=day.isoformat(), status="confirmed"
                )
                if not incident.get("urgent"):
                    orders = [o for o in orders if o["priority"] != "urgent"]
                chosen = sorted(orders, key=lambda o: (o["station_code"], o["product_code"]))[
                    : int(incident.get("count", 1))
                ]
                for order in chosen:
                    await self.api.call("POST", f"/orders/{order['id']}/postpone", "dispatcher")
                labels = ", ".join(f"{o['station_code']} {o['product_code']}" for o in chosen)
                self._note(report, incident, "fait", f"{len(chosen)} commande(s) reportée(s) : {labels}")
            elif kind == "count_variance":
                await self._count_variance(day, incident, report)
            elif kind == "receipt":
                await self._receipt_planned(day, incident, report)

    async def _unavailable(self, day: date, incident: dict[str, Any], report: DayReport) -> None:
        resource = "truck" if incident["kind"] == "truck_unavailable" else "driver"
        if resource == "truck":
            rows = await self.api.get_all("/trucks", "dispatcher")
            key = incident.get("truck")
            target = next((t for t in rows if t["plate"] == key), None) if key else rows[-1] if rows else None
            label = target and target["plate"]
        else:
            rows = await self.api.get_all("/drivers", "dispatcher")
            key = incident.get("driver")
            if key:
                target = next((d for d in rows if d["license_no"] == key), None)
            else:  # par défaut : un chauffeur sans camion habituel (ne prive pas le jeu d'un camion)
                target = next((d for d in rows if not d.get("default_truck_id")), rows[-1] if rows else None)
            label = target and target["full_name"]
        if target is None:
            self._note(report, incident, "sans objet", f"ressource introuvable : {key}")
            return
        days = int(incident.get("days", 1))
        body = {
            "resource": resource,
            "resource_id": target["id"],
            "starts_at": run_day._iso(local_midnight_utc(day)),
            "ends_at": run_day._iso(local_midnight_utc(day + timedelta(days=days))),
            "kind": incident.get("period_kind", "other"),
            "reason": incident.get("reason"),
        }
        await self.api.call("POST", "/availability/periods", "dispatcher", json=body, expected=(201,))
        self._note(report, incident, "fait", f"{label} indisponible {days} jour(s) (RJ-02)")

    async def _product(self, code: str) -> dict[str, Any]:
        return next(p for p in await self.api.get_all("/products", "supply") if p["code"] == code)

    async def _depot(self) -> dict[str, Any]:
        return (await self.api.get_all("/depots", "supply"))[0]

    async def _count_variance(self, day: date, incident: dict[str, Any], report: DayReport) -> None:
        """Crochet V1 (RS-02) : inventaire = déplaçable calculé + `variance_l`."""
        if not self.caps.stock:
            self._note(report, incident, "sauté", "lot V1 (stock) non intégré : `POST /stock/counts` absent")
            return
        product, depot = await self._product(incident["product"]), await self._depot()
        # Inventaire à 05:05, juste après la saisie du matin (05:00) et avant tout chargement du jour.
        moment = run_day._iso(local_midnight_utc(day) + timedelta(hours=5, minutes=5))
        stocks = await self.api.get_all("/stock/depots", "supply", at=moment)
        current = next(
            (s for s in stocks if s["depot_id"] == depot["id"] and s["product_id"] == product["id"]), None
        )
        movable = current["movable_l"] if current else 0.0
        body = {
            "depot_id": depot["id"],
            "product_id": product["id"],
            "movable_l": max(movable + float(incident["variance_l"]), 0.0),
            "occurred_at": moment,
        }
        result = (await self.api.call("POST", "/stock/counts", "supply", json=body)).json()
        self._note(
            report, incident, "fait", f"inventaire {incident['product']} : écart {result['variance_l']} L"
        )

    async def _receipt_planned(self, day: date, incident: dict[str, Any], report: DayReport) -> None:
        """Crochet V1 (RS-03) : réception prévue le matin, confirmée le soir (`late_min` de retard)."""
        if not self.caps.stock:
            self._note(
                report, incident, "sauté", "lot V1 (stock) non intégré : `POST /stock/receipts` absent"
            )
            return
        product, depot = await self._product(incident["product"]), await self._depot()
        hour, minute = (int(x) for x in str(incident.get("at", "14:00")).split(":"))
        expected = local_midnight_utc(day) + timedelta(hours=hour, minutes=minute)
        body = {
            "depot_id": depot["id"],
            "product_id": product["id"],
            "volume_l": float(incident["volume_l"]),
            "expected_at": run_day._iso(expected),
        }
        receipt = (
            await self.api.call("POST", "/stock/receipts", "supply", json=body, expected=(200, 201))
        ).json()
        incident["_receipt"] = (receipt["id"], expected)
        self._note(
            report,
            incident,
            "fait",
            f"réception prévue de {run_day._l(body['volume_l'])} à {hour:02d}:{minute:02d}",
        )

    async def compute_and_publish(self, day: date, report: DayReport) -> dict[str, Any] | None:
        """Étape 4 : calcul du jour et publication (sans retouche manuelle)."""
        plan_id = await self._wait(await self.api.start_compute(day, self.params))
        plan = await run_day.get_plan(self.api, plan_id)
        run_day.describe(plan, self.log)
        if not plan["trips"]:
            self.log("   aucune tournée : plan laissé en brouillon")
            report.unserved = len(plan["unserved"])
            return None
        return (await self.api.call("POST", f"/plans/{plan['id']}/publish", "dispatcher")).json()

    async def after_publication(self, rank: int, plan: dict[str, Any], report: DayReport) -> dict[str, Any]:
        """Étape 5 : pénurie déclarée par Supply puis reportée par le dispatcher (F6.3)."""
        for incident in self._incidents(rank, "apres_publication"):
            shortage = await run_day.declare_shortage(
                self.api,
                plan,
                product_code=incident.get("product", "GASOIL"),
                missing_l=float(incident.get("missing_l", 5000)),
            )
            _, after = await run_day.resolve_shortage(self.api, shortage)
            plan = after or plan
            hit = len(shortage["impacted_trips"])
            self._note(
                report,
                incident,
                "fait",
                f"{shortage['event']['summary']} — {hit} tournée(s) impactée(s), report",
            )
        return plan

    async def execute(self, day: date, rank: int, plan: dict[str, Any], report: DayReport) -> dict[str, Any]:
        """Étape 6 : tournées dans l'ordre des départs, avec panne et arrêt sauté éventuels."""
        incidents = {i["kind"]: i for i in self._incidents(rank, "execution")}
        breakdown = incidents.get("breakdown")
        skip = "skip_last_stop" in incidents
        option = (breakdown or {}).get("option", "reload_at_depot")
        if breakdown and option != "reload_at_depot" and not self.caps.breakdown_options:
            self._note(report, breakdown, "sauté", f"option {option} : lot V4 (pannes) non intégré")
            breakdown = None
        victim = run_day.breakdown_candidate(plan) if breakdown else None
        if breakdown and victim is None:
            self._note(report, breakdown, "sans objet", "aucune tournée ne se prête à la panne")
            breakdown = None
        while True:
            todo = [t for t in run_day.by_departure(plan["trips"]) if t["status"] == "planned"]
            if not todo:
                break
            trip = todo[0]
            if breakdown is not None and victim is not None and trip["seq"] == victim["seq"]:
                victim, plan = None, await self._break_down(day, trip, breakdown, report) or plan
                continue
            await run_day.run_trip(self.api, trip, skip_last=skip and len(todo) == 1)
            plan = await run_day.get_plan(self.api, plan["id"], "fleet")
        if skip:
            self._note(report, incidents["skip_last_stop"], "fait", "dernier arrêt de la journée sauté")
        return plan

    async def _break_down(
        self, day: date, trip: dict[str, Any], incident: dict[str, Any], report: DayReport
    ) -> dict[str, Any] | None:
        option = incident.get("option", "reload_at_depot")
        if option == "reload_at_depot":
            result = await run_day.break_down(self.api, trip)
        else:  # RP-02 à RP-04 (lot V4) : l'assistant donne la faisabilité et le camion de transbordement
            await run_day.load_and_depart(self.api, trip)
            delivered = await run_day.deliver_stop(self.api, trip["stops"][0])
            occurred = run_day._iso(run_day._ts(delivered["actual_departure_at"]) + timedelta(minutes=10))
            body = {
                "trip_id": trip["id"],
                "occurred_at": occurred,
                "reason": "Panne (scénario multi-jours)",
                "option": option,
                **BREAKDOWN_DEFAULTS.get(option, {}),
                **(incident.get("params") or {}),
            }
            wizard = (
                await self.api.call(
                    "GET",
                    "/events/breakdown-options",
                    "dispatcher",
                    params={"trip_id": trip["id"], "occurred_at": occurred},
                )
            ).json()
            choice = next(o for o in wizard["options"] if o["option"] == option)
            if option == "transfer_on_site" and "transfer_truck_id" not in body:
                eligible = [c for c in choice["replacement_truck_candidates"] if c["eligible"]]
                if eligible:
                    body["transfer_truck_id"] = eligible[0]["truck_id"]
            if not choice["available"] or (option == "transfer_on_site" and "transfer_truck_id" not in body):
                # Option impossible : la panne est traitée par le rechargement au dépôt (RP-01).
                why = choice.get("reason_unavailable") or "aucun camion de transbordement éligible"
                self.log(f"→ Option {option} impossible ({why}) : rechargement au dépôt")
                result = await run_day.declare_reload_breakdown(self.api, trip, occurred)
                option = f"reload_at_depot, au lieu de {incident['option']} : {why}"
            else:
                result = (
                    await self.api.call("POST", "/events/truck-breakdown", "dispatcher", json=body)
                ).json()
        if option.startswith("repair_on_site"):
            # RP-03 : dépanné sur place, le camion reprend sa tournée — ni période ni remise en service.
            self._note(
                report, incident, "fait", f"{trip['truck_plate']} en panne ({option}), dépanné sur place"
            )
            return result.get("plan")
        # RP-06 : indisponible jusqu'à la remise en service, pas seulement ce jour-là (période RJ-02).
        occurred_at = result["event"].get("occurred_at") or run_day._iso(
            local_midnight_utc(day) + timedelta(hours=12)
        )
        if await self._open_period("truck", trip["truck_id"]) is None:
            body = {
                "resource": "truck",
                "resource_id": trip["truck_id"],
                "starts_at": occurred_at,
                "kind": "breakdown",
                "reason": f"tournée {trip['seq']} du {day:%d/%m/%Y}",
            }
            await self.api.call("POST", "/availability/periods", "dispatcher", json=body, expected=(201,))
        repair = incident.get("repair_after_days")
        if repair:
            self.repairs.setdefault(day + timedelta(days=int(repair)), []).append(
                (trip["truck_id"], trip["truck_plate"])
            )
        until = (
            f"remise en service prévue le {day + timedelta(days=int(repair)):%d/%m/%Y}"
            if repair
            else "sans fin connue"
        )
        self._note(report, incident, "fait", f"{trip['truck_plate']} en panne ({option}), {until}")
        return result.get("plan")

    async def evening(self, day: date, rank: int, plan: dict[str, Any] | None, report: DayReport) -> None:
        """Étape 7 : produit gardé à bord la nuit (crochet V4 + V1), réception confirmée en retard."""
        for incident in self.scenario["schedule"].get(rank, []):
            if incident["kind"] == "receipt" and "_receipt" in incident:
                receipt_id, expected = incident.pop("_receipt")
                late = expected + timedelta(minutes=int(incident.get("late_min", 0)))
                body = {"volume_l": float(incident["volume_l"]), "occurred_at": run_day._iso(late)}
                await self.api.call("POST", f"/stock/receipts/{receipt_id}/confirm", "supply", json=body)
                self.log(f"→ Réception confirmée à {run_day.format_local_hm(late)}")
        for incident in self._incidents(rank, "soir"):
            if not self.caps.on_board:
                self._note(
                    report, incident, "sauté", "lots V4 / V1 non intégrés : issue du produit à bord absente"
                )
                continue
            evening_at = run_day._iso(local_midnight_utc(day) + timedelta(hours=20))  # soir du jour simulé
            boards = await self.api.get_all("/stock/on-board", "dispatcher", unsettled="true", at=evening_at)
            if not boards:
                self._note(report, incident, "sans objet", "aucun produit à bord non soldé ce soir")
                continue
            truck_id = boards[0]["truck_id"]
            body = {
                "outcome": "keep",
                "occurred_at": run_day._iso(local_midnight_utc(day) + timedelta(hours=20)),
            }
            await self.api.call("POST", f"/trucks/{truck_id}/on-board/settle", "dispatcher", json=body)
            self._note(
                report, incident, "fait", f"produit gardé à bord de {boards[0]['truck_plate']} pour la nuit"
            )

    async def summarize(self, day: date, plan: dict[str, Any] | None, report: DayReport) -> None:
        """Étape 8 : rapport du jour."""
        if plan is not None:
            plan = await run_day.get_plan(self.api, plan["id"], "manager")
            report.plan_id, report.plan_version = plan["id"], plan["version"]
            report.trips = len(plan["trips"])
            report.trucks_used = sorted({t["truck_plate"] for t in plan["trips"]})
            report.unserved = len(plan["unserved"])
            report.delivered_l = sum(
                d["actual_l"] or 0.0 for t in plan["trips"] for s in t["stops"] for d in s["deliveries"]
            )
        orders = await self.api.get_all("/orders", "manager", day=day.isoformat())
        report.orders_by_status = dict(Counter(o["status"] for o in orders))
        for row in await self.api.get_all("/availability/trucks", "manager", day=day.isoformat()):
            if not row["available_today"]:
                report.unavailable_trucks[row["plate"]] = row["day_reason"] or "indisponible"
        for row in await self.api.get_all("/availability/drivers", "manager", day=day.isoformat()):
            if not row["available_today"]:
                report.unavailable_drivers[row["full_name"]] = row["day_reason"] or "indisponible"

    # ----- journée et suite de journées

    async def run_one(self, rank: int) -> DayReport:
        day = self.start + timedelta(days=rank - 1)
        report = DayReport(rank=rank, day=day.isoformat())
        checkpoint = local_midnight_utc(day + timedelta(days=1))
        self.log(f"\n=== Jour {rank} : {day:%d/%m/%Y} ===")
        await self.repair_trucks(day)
        await self.prepare(day, rank, report)
        await self._check(report, "préparation", checkpoint)
        await self.replan(day, report)
        await self.morning(day, rank, report)
        await self._check(report, "matin", checkpoint)
        plan = await self.compute_and_publish(day, report)
        await self._check(report, "publication", checkpoint)
        if plan is not None:
            plan = await self.after_publication(rank, plan, report)
            plan = await self.execute(day, rank, plan, report)
            await self._check(report, "exécution", checkpoint)
        await self.evening(day, rank, plan, report)
        await self._check(report, "soir", checkpoint)
        await self.summarize(day, plan, report)
        for line in report.lines():
            self.log(line)
        return report

    async def run(self, admin: tuple[str, str] = load_demo.DEFAULT_ADMIN) -> list[DayReport]:
        self.admin = admin
        self.caps = await Capabilities.probe(self.api)
        missing = [
            name
            for name, ok in (("V1 stock", self.caps.stock), ("V4 pannes", self.caps.breakdown_options))
            if not ok
        ]
        if missing:
            self.log(
                f"→ Lots non intégrés ({', '.join(missing)}) : les incidents qui en dépendent seront sautés"
            )
        return [await self.run_one(rank) for rank in range(1, self.scenario["days"] + 1)]


async def run_days(
    api: DemoApi,
    scenario: dict[str, Any] | None = None,
    *,
    hooks: Hooks | None = None,
    admin: tuple[str, str] = load_demo.DEFAULT_ADMIN,
) -> list[DayReport]:
    """Rejoue les journées du scénario (défaut : `DEFAULT_SCENARIO`). Renvoie un rapport par jour."""
    runner = DayRunner(api, parse_scenario(scenario or DEFAULT_SCENARIO), hooks)
    return await runner.run(admin)


async def _main(args: argparse.Namespace) -> list[DayReport]:
    scenario = read_scenario(args.scenario) if args.scenario else dict(DEFAULT_SCENARIO)
    if args.days:
        scenario["days"] = args.days
    if args.start:
        scenario["start"] = args.start
    if args.fixture:
        scenario["fixture"] = args.fixture
    base_url = args.base_url.rstrip("/")
    if not base_url.endswith("/api/v1"):
        base_url += "/api/v1"
    hooks = Hooks(conservation=None if args.no_conservation else default_conservation)
    async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as client:
        reports = await run_days(DemoApi(client), scenario, hooks=hooks)
    if args.json:
        args.json.write_text(
            json.dumps([asdict(r) for r in reports], ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return reports


def main() -> None:
    parser = argparse.ArgumentParser(description="Rejoue N journées consécutives par l'API (RJ-06).")
    parser.add_argument(
        "scenario", nargs="?", type=Path, help="scénario YAML ou JSON (défaut : scénario intégré)"
    )
    parser.add_argument("--fixture", choices=export_fixture.FIXTURES, help="jeu (remplace celui du scénario)")
    parser.add_argument("--days", type=int, help="nombre de jours (remplace celui du scénario)")
    parser.add_argument("--start", type=date.fromisoformat, help="premier jour (défaut : jour du jeu)")
    parser.add_argument("--base-url", default="http://localhost:8000", help="adresse de l'API")
    parser.add_argument("--json", type=Path, help="écrire les rapports du jour dans ce fichier JSON")
    parser.add_argument(
        "--no-conservation", action="store_true", help="ne pas vérifier RS-06 (API sur une autre machine)"
    )
    args = parser.parse_args()
    try:
        asyncio.run(_main(args))
    except DemoError as exc:
        print(f"✘ {exc}", file=sys.stderr)
        sys.exit(1)
    except httpx.HTTPError as exc:
        print(f"✘ API injoignable ({args.base_url}) : {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
