"""Registre des mouvements de stock (addendum V2, §2). Lot V1.

Un mouvement est immuable (RS-05) : une erreur se corrige par un mouvement `adjustment` qui référence le
mouvement annulé (`cancels_id`) ; le mouvement annulé passe au statut `cancelled` (seule modification permise,
tracée par le journal d'audit). Unité : litres observés (RS-04). Heures en UTC (RM-20).

Références historiques (`trip_id`, `loading_line_id`, `delivery_id`, `event_id`) : identifiants sans clé
étrangère, car l'objet référencé peut être remplacé (ressaisie d'un bon) ou supprimé alors que le mouvement,
lui, reste au registre.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Numeric, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin
from app.core.enums import StockMovementKind, StockMovementStatus, enum_col

Liters = Numeric(12, 2)


class StockMovement(Base, IdMixin, TimestampMixin):
    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("volume_l >= 0", name="ck_stock_movements_volume_nonneg"),
        CheckConstraint("kind = 'count' OR volume_l > 0", name="ck_stock_movements_volume_positive"),
        Index("ix_stock_movements_product_occurred", "product_id", "occurred_at"),
        Index("ix_stock_movements_depot_product_occurred", "depot_id", "product_id", "occurred_at"),
        Index("ix_stock_movements_truck_occurred", "truck_id", "occurred_at"),
        Index("ix_stock_movements_kind_status", "kind", "status"),
    )

    # Ordre d'enregistrement : départage deux mouvements de même `occurred_at`.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    kind: Mapped[StockMovementKind] = mapped_column(enum_col(StockMovementKind))
    status: Mapped[StockMovementStatus] = mapped_column(
        enum_col(StockMovementStatus), default=StockMovementStatus.DONE
    )
    # Moment constaté (ou prévu pour une réception `planned`), en UTC.
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    # Litres observés ; pour un inventaire (`count`) : valeur saisie du déplaçable (≥ 0).
    volume_l: Mapped[Decimal] = mapped_column(Liters)
    # Dépôt : origine d'un chargement, destination d'une réception ou d'un retour, objet d'un inventaire.
    depot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("depots.id"))
    truck_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("trucks.id"))
    compartment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("truck_compartments.id"))
    to_truck_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("trucks.id"))
    to_compartment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("truck_compartments.id"))
    station_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stations.id"))
    # Dépôt d'origine du produit en transit concerné (chargement d'origine, conservé après transbordement).
    origin_depot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("depots.id"))
    trip_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    loading_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    delivery_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    cancels_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stock_movements.id"), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    # Écart d'inventaire (RS-02) : saisie − déplaçable calculé juste avant ; None au premier inventaire.
    variance_l: Mapped[Decimal | None] = mapped_column(Liters)
    refs: Mapped[dict] = mapped_column(JSONB, default=dict)
