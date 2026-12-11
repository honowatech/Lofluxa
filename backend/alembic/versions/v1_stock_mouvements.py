"""registre des mouvements de stock (addendum V2) et reprise des saisies de stock en inventaires

Revision ID: v1_stock_mouvements
Revises: l4_depot_stock_effacable

Reprise (RS-01, RS-02) : chaque saisie non effacée de `daily_depot_stocks` devient un inventaire `count`
(`occurred_at = entered_at`, auteur conservé), sans écart d'inventaire enregistré : les chargements d'avant
la V2 ne sont pas au registre, un écart calculé entre deux saisies reprises serait faux (question V1-2).
Une saisie effacée (`available_l` nul) n'a pas d'équivalent au registre : ignorée (question V1-1). Étape
idempotente : une saisie déjà reprise (`refs.daily_depot_stock_id`) n'est pas reprise deux fois.
`daily_depot_stocks` reste en place, lisible pour compatibilité.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "v1_stock_mouvements"
down_revision = "l4_depot_stock_effacable"
branch_labels = None
depends_on = None

# Reprise des saisies de stock en inventaires (idempotente ; testée par tests/integration/stock).
BACKFILL_SQL = """
INSERT INTO stock_movements (
    id, kind, status, occurred_at, product_id, volume_l, depot_id, variance_l, refs, created_by
)
SELECT gen_random_uuid(), 'count', 'done', s.entered_at, s.product_id, s.available_l, s.depot_id, NULL,
       jsonb_build_object('daily_depot_stock_id', s.id::text, 'source', 'daily_depot_stocks'),
       s.entered_by
FROM daily_depot_stocks s
WHERE s.available_l IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM stock_movements m WHERE m.refs ->> 'daily_depot_stock_id' = s.id::text
  )
ORDER BY s.entered_at, s.id
"""


def upgrade() -> None:
    op.create_table(
        "stock_movements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("volume_l", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("depot_id", sa.Uuid(), nullable=True),
        sa.Column("truck_id", sa.Uuid(), nullable=True),
        sa.Column("compartment_id", sa.Uuid(), nullable=True),
        sa.Column("to_truck_id", sa.Uuid(), nullable=True),
        sa.Column("to_compartment_id", sa.Uuid(), nullable=True),
        sa.Column("station_id", sa.Uuid(), nullable=True),
        sa.Column("origin_depot_id", sa.Uuid(), nullable=True),
        sa.Column("trip_id", sa.Uuid(), nullable=True),
        sa.Column("loading_line_id", sa.Uuid(), nullable=True),
        sa.Column("delivery_id", sa.Uuid(), nullable=True),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("cancels_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("variance_l", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint("volume_l >= 0", name="ck_stock_movements_volume_nonneg"),
        sa.CheckConstraint("kind = 'count' OR volume_l > 0", name="ck_stock_movements_volume_positive"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["depot_id"], ["depots.id"]),
        sa.ForeignKeyConstraint(["truck_id"], ["trucks.id"]),
        sa.ForeignKeyConstraint(["compartment_id"], ["truck_compartments.id"]),
        sa.ForeignKeyConstraint(["to_truck_id"], ["trucks.id"]),
        sa.ForeignKeyConstraint(["to_compartment_id"], ["truck_compartments.id"]),
        sa.ForeignKeyConstraint(["station_id"], ["stations.id"]),
        sa.ForeignKeyConstraint(["origin_depot_id"], ["depots.id"]),
        sa.ForeignKeyConstraint(["cancels_id"], ["stock_movements.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("seq"),
    )
    op.create_index("ix_stock_movements_product_occurred", "stock_movements", ["product_id", "occurred_at"])
    op.create_index(
        "ix_stock_movements_depot_product_occurred",
        "stock_movements",
        ["depot_id", "product_id", "occurred_at"],
    )
    op.create_index("ix_stock_movements_truck_occurred", "stock_movements", ["truck_id", "occurred_at"])
    op.create_index("ix_stock_movements_kind_status", "stock_movements", ["kind", "status"])
    for column in ("trip_id", "loading_line_id", "delivery_id", "event_id", "cancels_id"):
        op.create_index(f"ix_stock_movements_{column}", "stock_movements", [column])

    # Reprise des saisies existantes en inventaires (idempotente).
    op.execute(BACKFILL_SQL)


def downgrade() -> None:
    op.drop_table("stock_movements")
