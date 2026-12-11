"""Énumérations partagées (stockées en VARCHAR, sans type ENUM natif PostgreSQL).

Pour ajouter une valeur : l'ajouter ici, aucune migration n'est nécessaire.
"""

from enum import StrEnum

from sqlalchemy import Enum as SAEnum


def enum_col(enum_cls: type[StrEnum]) -> SAEnum:
    """Type de colonne pour une StrEnum : VARCHAR(32) contenant la *valeur* de l'énumération."""
    return SAEnum(
        enum_cls,
        native_enum=False,
        create_constraint=False,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Role(StrEnum):
    DISPATCHER = "dispatcher"
    FLEET = "fleet"
    SUPPLY = "supply"
    MANAGER = "manager"
    ADMIN = "admin"


class DepotOperator(StrEnum):
    SCDP = "scdp"
    INTERNAL = "internal"
    THIRD_PARTY = "third_party"


class CarrierType(StrEnum):
    OWN = "own"
    THIRD_PARTY = "third_party"


class TruckSize(StrEnum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"

    @property
    def rank(self) -> int:
        """Ordre des gabarits : small < medium < large (RM-09)."""
        return {"small": 0, "medium": 1, "large": 2}[self.value]


class TruckStatus(StrEnum):
    AVAILABLE = "available"
    MAINTENANCE = "maintenance"
    BROKEN = "broken"
    RESERVED = "reserved"


class DriverStatus(StrEnum):
    AVAILABLE = "available"
    REST = "rest"
    LEAVE = "leave"
    SICK = "sick"


class OrderPriority(StrEnum):
    NORMAL = "normal"
    URGENT = "urgent"


class OrderStatus(StrEnum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    PLANNED = "planned"
    LOADED = "loaded"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    POSTPONED = "postponed"


class OrderSource(StrEnum):
    MANUAL = "manual"
    IMPORT = "import"


class PlanKind(StrEnum):
    COMPUTED = "computed"
    MANUAL_REFERENCE = "manual_reference"
    REPLAY = "replay"


class PlanStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class TripStatus(StrEnum):
    PLANNED = "planned"
    AT_DEPOT = "at_depot"
    LOADED = "loaded"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class StopStatus(StrEnum):
    PENDING = "pending"
    DELIVERED = "delivered"
    SKIPPED = "skipped"


class UnservedReason(StrEnum):
    NO_TRUCK = "no_truck"  # aucun camion affectable / capacité de flotte épuisée
    NO_DRIVER = "no_driver"
    DEPOT_STOCK = "depot_stock"  # produit indisponible au dépôt (RM-08)
    TIME_WINDOW = "time_window"  # fenêtre horaire impossible (RM-10)
    TRUCK_SIZE = "truck_size"  # aucun camion au gabarit accepté par la station (RM-09)
    COMPARTMENT = "compartment"  # pas de compartiment compatible (RM-05/06/07)
    SERVICE_DURATION = "service_duration"  # durée max de service (RM-11)
    OTHER = "other"


class Severity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"


class EventType(StrEnum):
    TRUCK_BREAKDOWN = "truck_breakdown"
    DRIVER_UNAVAILABLE = "driver_unavailable"
    PRODUCT_SHORTAGE = "product_shortage"
    MANUAL_EDIT = "manual_edit"
    PUBLISH = "publish"
    REPLAN = "replan"
    LOADING_RECORDED = "loading_recorded"
    DELIVERY_RECORDED = "delivery_recorded"
    STOCK_COUNT = "stock_count"  # inventaire avec écart (RS-02)
    STOCK_RECEIPT = "stock_receipt"  # réception prévue ou réalisée (RS-03)
    ON_BOARD_OUTCOME = "on_board_outcome"  # issue du produit à bord (RS-11)
    TRUCK_REPAIRED = "truck_repaired"  # remise en service (RP-06)


class StockMovementKind(StrEnum):
    """Nature d'un mouvement de stock (addendum V2, §2)."""

    COUNT = "count"  # inventaire Supply du stock déplaçable (RS-01, RS-02)
    RECEIPT = "receipt"  # réception au dépôt (RS-03)
    LOADING = "loading"  # dépôt → compartiment
    DELIVERY = "delivery"  # compartiment → station
    RETURN = "return"  # compartiment → dépôt (retour en cuve, RS-11)
    TRANSFER = "transfer"  # compartiment → compartiment d'un autre camion (RS-11, RP-02)
    LOSS = "loss"  # compartiment → extérieur (RS-11, RP-04)
    ADJUSTMENT = "adjustment"  # annulation d'un mouvement (RS-05)


class StockMovementStatus(StrEnum):
    PLANNED = "planned"  # réception prévue (RS-03) : ne compte que dans les projections
    DONE = "done"
    CANCELLED = "cancelled"  # annulé par un mouvement `adjustment` (RS-05)


class BreakdownOption(StrEnum):
    """Options proposées à la déclaration d'une panne (addendum V2, §5)."""

    RELOAD_AT_DEPOT = "reload_at_depot"  # RP-01
    TRANSFER_ON_SITE = "transfer_on_site"  # RP-02
    REPAIR_ON_SITE = "repair_on_site"  # RP-03
    LOSS = "loss"  # RP-04


class OnBoardOutcome(StrEnum):
    """Issue du produit à bord non soldé (RS-11)."""

    RETURN = "return"
    TRANSFER = "transfer"
    LOSS = "loss"
    KEEP = "keep"


class ImportKind(StrEnum):
    STATIONS = "stations"
    TRUCKS = "trucks"
    DRIVERS = "drivers"
    DEPOTS = "depots"
    ORDERS = "orders"
    REFERENCE_DAY = "reference_day"


class ImportStatus(StrEnum):
    PREVIEWED = "previewed"
    APPLIED = "applied"
    REJECTED = "rejected"


class UnavailabilityKind(StrEnum):
    """Nature d'une période d'indisponibilité d'un camion ou d'un chauffeur (RJ-02, lot V5)."""

    BREAKDOWN = "breakdown"  # panne (RP-06), ouverte par la déclaration, close par la remise en service
    MAINTENANCE = "maintenance"
    LEAVE = "leave"  # congé
    OTHER = "other"
