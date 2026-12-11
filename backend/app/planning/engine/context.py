"""Préparation d'un calcul : ressources utilisables, déductions des tournées verrouillées (RM-17),
commandes planifiables et commandes écartées d'emblée avec leur raison (F4.4)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.core.enums import OrderPriority, UnservedReason
from app.planning.domain import (
    CompartmentLoadD,
    DeliveryD,
    DepotD,
    Matrix,
    OrderD,
    Params,
    PlanningProblem,
    StationD,
    StopD,
    TripD,
    TruckD,
    UnservedD,
    Window,
)
from app.planning.engine.compartments import (
    assign_compartments,
    free_truck,
    loaded_volumes,
    on_board_volumes,
    product_capacity_l,
    total_capacity_l,
)
from app.planning.engine.drivers import expected_drivers
from app.planning.timing import stop_windows


@dataclass(frozen=True, slots=True)
class Candidate:
    """Commande planifiable : volume retenu (≤ demandé, RM-16), fenêtres et camions compatibles."""

    order: OrderD
    volume_l: float
    min_volume_l: float  # plancher de livraison partielle (RM-16)
    windows: tuple[Window, ...]
    truck_ids: frozenset[str]

    @property
    def urgent(self) -> bool:
        return self.order.priority == OrderPriority.URGENT


@dataclass(slots=True)
class Context:
    problem: PlanningProblem
    matrix: Matrix
    params: Params
    stations: dict[str, StationD]
    depots: dict[str, DepotD]
    trucks: dict[str, TruckD]
    orders: dict[str, OrderD]
    usable_trucks: list[TruckD]  # affectables (RM-04) et pouvant recevoir un chauffeur (RM-03)
    driverless_trucks: list[TruckD]  # affectables mais sans chauffeur possible
    stock: dict[tuple[str, str], float]  # stock restant par (dépôt, produit), tournées verrouillées déduites
    locked_by_truck: dict[str, list[TripD]]
    locked_order_ids: set[str]
    # Créneaux interdits à chaque camion (RM-02) : ses tournées figées, plus celles que son chauffeur
    # prévu fait sur un autre camion (autre plan publié du jour, camion immobilisé depuis…).
    busy_by_truck: dict[str, list[TripD]] = field(default_factory=dict)
    # Produit à bord en début de journée (RJ-03), par camion utilisable : ses compartiments sont pleins.
    carried: dict[str, list[CompartmentLoadD]] = field(default_factory=dict)
    # Camions dont la première tournée calculée peut livrer le produit à bord (aucune tournée figée).
    delivers_on_board: set[str] = field(default_factory=set)
    # Stock restant après déduction des seules tournées verrouillées (base du recalcul de `stock`).
    base_stock: dict[tuple[str, str], float] = field(default_factory=dict)
    _fit_cache: dict[tuple, bool] = field(default_factory=dict)
    _loads_cache: dict[tuple, list[CompartmentLoadD] | None] = field(default_factory=dict)

    @property
    def margin_pct(self) -> float:
        return self.params.compartment_safety_margin_pct

    def wait_load_s(self, depot_id: str) -> int:
        """Attente + chargement au dépôt : délai entre l'arrivée au dépôt et le départ."""
        return self.problem.depot_wait_s(self.depots[depot_id]) + self.problem.loading_s()

    def unload_s(self, station_id: str) -> int:
        return self.problem.unload_s(self.stations[station_id])

    def stock_left(self, depot_id: str, product_id: str) -> float:
        """Stock restant ; infini si non renseigné (RM-08 : simple avertissement)."""
        return self.stock.get((depot_id, product_id), math.inf)

    def fits(self, truck: TruckD, volumes: dict[str, float]) -> bool:
        """Vrai si les volumes tiennent dans les compartiments du camion (RM-05/06/07), avec mémoire."""
        key = (
            truck.id,
            tuple(c.id for c in truck.compartments),
            tuple(sorted((p, round(v, 3)) for p, v in volumes.items() if v > 0)),
        )
        cached = self._fit_cache.get(key)
        if cached is None:
            cached = assign_compartments(truck, volumes, self.margin_pct) is not None
            self._fit_cache[key] = cached
        return cached

    # ------------------------------------------------------------------ produit à bord (RJ-03)

    def carried_volumes(self, truck_id: str) -> dict[str, float]:
        """Produit à bord en début de journée, par produit (vide sans produit à bord)."""
        return on_board_volumes(self.carried.get(truck_id, []))

    def loading_truck(self, truck_id: str) -> TruckD:
        """Compartiments où le moteur peut charger : ceux qui ne portent pas de produit à bord."""
        return free_truck(self.trucks[truck_id], self.carried.get(truck_id, []))

    def first_trip_volumes(self, truck_id: str) -> dict[str, float]:
        """Produit à bord livrable par la première tournée du camion (vide si elle ne peut pas en livrer)."""
        return self.carried_volumes(truck_id) if truck_id in self.delivers_on_board else {}

    def fits_trip(self, truck_id: str, volumes: dict[str, float], on_board: list[CompartmentLoadD]) -> bool:
        """Vrai si une tournée qui part avec `on_board` peut livrer `volumes` : le produit à bord sert
        d'abord, le complément tient dans les compartiments vides (RM-05/06/07). Même calcul que
        `compartments.complementary_loads`."""
        if not on_board and truck_id not in self.carried:
            return self.fits(self.trucks[truck_id], volumes)
        if not on_board:  # compartiments à bord réservés (camion à tournées figées)
            return self.fits(self.loading_truck(truck_id), volumes)
        return self.fits(free_truck(self.trucks[truck_id], on_board), loaded_volumes(volumes, on_board))

    def trip_loads(self, trip: TripD) -> list[CompartmentLoadD] | None:
        """Plan de chargement au dépôt d'une tournée calculée : même résultat que
        `compartments.complementary_loads`, avec mémoire."""
        volumes = trip.volumes_by_product()
        if trip.on_board:
            truck = free_truck(self.trucks[trip.truck_id], trip.on_board)
            volumes = loaded_volumes(volumes, trip.on_board)
        else:
            truck = self.loading_truck(trip.truck_id)
        key = (
            truck.id,
            tuple(c.id for c in truck.compartments),
            tuple(sorted((p, v) for p, v in volumes.items() if v > 0)),
        )
        if key not in self._loads_cache:
            self._loads_cache[key] = assign_compartments(truck, volumes, self.margin_pct)
        loads = self._loads_cache[key]
        if loads is None:
            return None
        return [CompartmentLoadD(x.compartment_id, x.product_id, x.planned_l) for x in loads]

    def slot_capacity_l(self, truck_id: str, product_id: str | None, carried: dict[str, float]) -> float:
        """Capacité d'un véhicule du modèle pour un produit (`None` : tous produits) : compartiments où
        charger, plus le produit à bord qu'il peut livrer (`carried`)."""
        truck = self.loading_truck(truck_id)
        if product_id is None:
            return total_capacity_l(truck, self.margin_pct) + sum(carried.values())
        return product_capacity_l(truck, product_id, self.margin_pct) + carried.get(product_id, 0.0)

    def refresh_stock(self, trips: list[TripD]) -> None:
        """Stock restant = stock après tournées verrouillées − chargements au dépôt des tournées calculées
        (le produit déjà à bord ne sort pas du dépôt, RS-09)."""
        self.stock = dict(self.base_stock)
        for trip in trips:
            for product_id, volume in loaded_volumes(trip.volumes_by_product(), trip.on_board).items():
                key = (trip.depot_id, product_id)
                if key in self.stock:
                    self.stock[key] = max(0.0, self.stock[key] - volume)

    def stock_ok(self, trips: list[TripD]) -> bool:
        """RM-08 : les chargements au dépôt des tournées calculées tiennent dans le stock restant."""
        used: dict[tuple[str, str], float] = {}
        for trip in trips:
            for product_id, volume in loaded_volumes(trip.volumes_by_product(), trip.on_board).items():
                key = (trip.depot_id, product_id)
                used[key] = used.get(key, 0.0) + volume
        return all(v <= self.base_stock[k] + 1e-6 for k, v in used.items() if k in self.base_stock)

    def locked_loadings(self, truck_id: str, depot_id: str) -> int:
        """RM-14 : une tournée figée sans chargement au dépôt (RP-02, RP-03, RJ-03) ne compte pas."""
        return sum(
            1 for t in self.locked_by_truck.get(truck_id, []) if t.depot_id == depot_id and t.loads_at_depot
        )

    def free_loadings(self, truck_id: str, depot_id: str) -> int:
        """RM-14 : chargements encore possibles pour ce camion à ce dépôt."""
        return self.problem.max_loadings(self.depots[depot_id]) - self.locked_loadings(truck_id, depot_id)

    def locked_duration_s(self, truck_id: str) -> int:
        """RM-11 : service déjà fait par le camion et son chauffeur prévu sur des tournées figées."""
        return sum(max(0, t.return_s - t.depart_s) for t in self.busy_trips(truck_id))

    def busy_trips(self, truck_id: str) -> list[TripD]:
        """Tournées figées dont le camion ne peut pas chevaucher les horaires (RM-02)."""
        return self.busy_by_truck.get(truck_id, self.locked_by_truck.get(truck_id, []))

    def depot_start_windows(self, depot_id: str) -> list[Window]:
        """Créneaux d'arrivée au dépôt admissibles : horaires du dépôt à partir du début de journée."""
        day_start = self.params.day_start_s
        return [
            (max(s, day_start), e) for s, e in sorted(self.depots[depot_id].windows) if e >= max(s, day_start)
        ]


def order_windows(problem: PlanningProblem, order: OrderD) -> tuple[Window, ...]:
    """Fenêtres d'arrivée admissibles d'une commande seule (RM-10) — même calcul que `timing`."""
    probe = StopD(seq=1, station_id=order.station_id, deliveries=[DeliveryD(order.id, order.product_id, 0.0)])
    return stop_windows(problem, probe)


def build_context(problem: PlanningProblem, matrix: Matrix) -> Context:
    stock = dict(problem.depot_stocks)
    locked_by_truck: dict[str, list[TripD]] = {}
    locked_order_ids: set[str] = set()
    for trip in problem.locked_trips:
        locked_by_truck.setdefault(trip.truck_id, []).append(trip)
        for stop in trip.stops:
            locked_order_ids.update(d.order_id for d in stop.deliveries)
        if trip.loaded or not trip.loads_at_depot:
            # Déjà chargée : son volume a quitté le déplaçable constaté (V3-8, RM-08 V2) ; sans chargement au
            # dépôt (RP-02, RP-03, RJ-03) : rien ne sort du stock.
            continue
        # Seul le chargement au dépôt sort du stock : le produit déjà à bord n'en vient pas (RS-09).
        volumes = loaded_volumes(trip.volumes_by_product(), trip.on_board)
        if not trip.volumes_by_product():
            # tournée verrouillée décrite seulement par son plan de chargement
            volumes = {}
            for load in trip.loads:
                volumes[load.product_id] = volumes.get(load.product_id, 0.0) + load.planned_l
        for product_id, volume in volumes.items():
            key = (trip.depot_id, product_id)
            if key in stock:
                stock[key] = max(0.0, stock[key] - volume)

    affectable = [t for t in problem.trucks if t.affectable and t.compartments]
    drivers = expected_drivers(problem, affectable)
    drivable = set(drivers)
    # RM-02 / RM-11 : le chauffeur prévu d'un camion peut être engagé sur un autre camion par une
    # tournée figée (autre plan publié du jour) ; ce créneau et cette durée sont pris au camion.
    busy_by_truck: dict[str, list[TripD]] = {}
    for truck_id in drivable:
        busy = list(locked_by_truck.get(truck_id, []))
        busy.extend(
            t for t in problem.locked_trips if t.driver_id == drivers[truck_id] and t.truck_id != truck_id
        )
        busy_by_truck[truck_id] = busy
    # RJ-03 : produit à bord des camions utilisables (compartiments connus, volume positif).
    carried: dict[str, list[CompartmentLoadD]] = {}
    for truck in affectable:
        if truck.id not in drivable:
            continue
        known = {c.id for c in truck.compartments}
        lines = [
            CompartmentLoadD(x.compartment_id, x.product_id, float(x.planned_l))
            for x in problem.on_board.get(truck.id, [])
            if x.compartment_id in known and x.planned_l > 0
        ]
        if lines:
            carried[truck.id] = lines
    return Context(
        problem=problem,
        matrix=matrix,
        params=problem.params,
        stations={s.id: s for s in problem.stations},
        depots={d.id: d for d in problem.depots},
        trucks={t.id: t for t in problem.trucks},
        orders={o.id: o for o in problem.orders},
        usable_trucks=[t for t in affectable if t.id in drivable],
        driverless_trucks=[t for t in affectable if t.id not in drivable],
        stock=stock,
        locked_by_truck=locked_by_truck,
        locked_order_ids=locked_order_ids,
        busy_by_truck=busy_by_truck,
        carried=carried,
        delivers_on_board={t for t in carried if not locked_by_truck.get(t)},
        base_stock=dict(stock),
    )


def _liters(volume: float) -> str:
    return f"{volume:,.0f}".replace(",", " ") + " L"


def classify_orders(ctx: Context) -> tuple[list[Candidate], list[UnservedD]]:
    """Sépare les commandes planifiables de celles qu'aucune tournée ne peut servir, raison à l'appui."""
    problem, params, matrix = ctx.problem, ctx.params, ctx.matrix
    candidates: list[Candidate] = []
    rejected: list[UnservedD] = []
    known_nodes = set(matrix.node_ids)

    def reject(order: OrderD, reason: UnservedReason, text: str) -> None:
        rejected.append(UnservedD(order.id, reason, text))

    for order in problem.orders:
        if order.id in ctx.locked_order_ids:
            continue  # déjà servie par une tournée verrouillée (RM-17)
        station = ctx.stations.get(order.station_id)
        if station is None or order.station_id not in known_nodes:
            reject(
                order,
                UnservedReason.OTHER,
                "Station inconnue du calcul (référentiel ou matrice de distances).",
            )
            continue
        if order.requested_l <= 0:
            reject(order, UnservedReason.OTHER, "Volume demandé nul ou négatif.")
            continue
        min_volume = order.requested_l * params.partial_delivery_min_pct / 100.0

        # --- camions : RM-04, chauffeur, RM-09, RM-07/RM-05
        if not ctx.usable_trucks:
            if ctx.driverless_trucks:
                reject(
                    order,
                    UnservedReason.NO_DRIVER,
                    "Aucun chauffeur affectable pour les camions disponibles.",
                )
            else:
                reject(order, UnservedReason.NO_TRUCK, "Aucun camion affectable ce jour.")
            continue
        sized = [t for t in ctx.usable_trucks if t.size.rank <= station.max_truck_size.rank]
        if not sized:
            if any(t.size.rank <= station.max_truck_size.rank for t in ctx.driverless_trucks):
                reject(
                    order, UnservedReason.NO_DRIVER, "Les camions au gabarit accepté n'ont pas de chauffeur."
                )
            else:
                reject(
                    order,
                    UnservedReason.TRUCK_SIZE,
                    "Aucun camion disponible au gabarit accepté par la station "
                    f"({station.max_truck_size.value} au maximum).",
                )
            continue
        capacities = {
            t.id: max(
                product_capacity_l(t, order.product_id, ctx.margin_pct),
                ctx.slot_capacity_l(t.id, order.product_id, ctx.first_trip_volumes(t.id)),
            )
            for t in sized
        }
        # RJ-03 : produit à bord livrable sans passer par le stock du dépôt.
        carried_best = max(
            (ctx.first_trip_volumes(t.id).get(order.product_id, 0.0) for t in sized), default=0.0
        )
        best_capacity = max(capacities.values())
        if best_capacity < min_volume or best_capacity <= 0:
            reject(
                order,
                UnservedReason.COMPARTMENT,
                "Aucun camion compatible n'a de compartiments suffisants pour ce produit "
                f"(au mieux {_liters(best_capacity)}).",
            )
            continue

        # --- fenêtres (RM-10) et durée de service (RM-11), depuis le dépôt le plus favorable
        windows = order_windows(problem, order)
        if not windows:
            reject(
                order,
                UnservedReason.TIME_WINDOW,
                "La fenêtre de la commande ne recoupe pas les horaires de la station.",
            )
            continue
        unload = ctx.unload_s(station.id)
        in_time = False
        in_duration = False
        depot_open = False
        stocks: list[float] = []
        for depot in problem.depots:
            starts = ctx.depot_start_windows(depot.id)
            if not starts:
                continue
            depot_open = True
            go, back = matrix.duration(depot.id, station.id), matrix.duration(station.id, depot.id)
            duration_ok = go + unload + back <= params.max_service_s
            time_ok = starts[0][0] + ctx.wait_load_s(depot.id) + go <= windows[-1][1]
            # RJ-03 : livré par le produit à bord, sans attente ni chargement, dès le début de journée.
            on_board_ok = carried_best >= min_volume and params.day_start_s + go <= windows[-1][1]
            in_time = in_time or time_ok or on_board_ok
            in_duration = in_duration or duration_ok
            if time_ok and duration_ok:
                stocks.append(ctx.stock_left(depot.id, order.product_id) + carried_best)
            elif on_board_ok and duration_ok:
                stocks.append(carried_best)
        if not stocks:
            if not depot_open:
                reject(order, UnservedReason.OTHER, "Aucun dépôt n'est ouvert ce jour.")
            elif not in_duration:
                reject(
                    order,
                    UnservedReason.SERVICE_DURATION,
                    "L'aller-retour depuis le dépôt le plus proche dépasse la durée maximale de service.",
                )
            else:
                reject(
                    order,
                    UnservedReason.TIME_WINDOW,
                    "Impossible d'arriver dans la fenêtre de réception, même en partant dès l'ouverture.",
                )
            continue

        # --- stock dépôt (RM-08)
        best_stock = max(stocks)
        if best_stock < min_volume or best_stock <= 0:
            reject(
                order,
                UnservedReason.DEPOT_STOCK,
                f"Stock dépôt insuffisant pour ce produit (au mieux {_liters(best_stock)} disponibles).",
            )
            continue

        volume = min(order.requested_l, best_capacity, best_stock)
        candidates.append(
            Candidate(
                order=order,
                volume_l=volume,
                min_volume_l=min(min_volume, volume),
                windows=windows,
                truck_ids=frozenset(tid for tid, cap in capacities.items() if cap >= min_volume and cap > 0),
            )
        )
    return candidates, rejected
