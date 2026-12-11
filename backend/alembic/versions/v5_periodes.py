"""multi-jours : indisponibilités avec début et fin (RJ-02), jour d'origine des commandes replanifiées (RJ-04)

Revision ID: v5_periodes
Revises: l4_depot_stock_effacable
"""

import sqlalchemy as sa

from alembic import op

revision = "v5_periodes"
down_revision = "l4_depot_stock_effacable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "unavailability_periods",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("truck_id", sa.Uuid(), sa.ForeignKey("trucks.id"), nullable=True),
        sa.Column("driver_id", sa.Uuid(), sa.ForeignKey("drivers.id"), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint("(truck_id IS NULL) <> (driver_id IS NULL)", name="ck_period_one_resource"),
        sa.CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_period_bounds"),
    )
    op.create_index("ix_unavailability_periods_truck", "unavailability_periods", ["truck_id", "starts_at"])
    op.create_index("ix_unavailability_periods_driver", "unavailability_periods", ["driver_id", "starts_at"])
    op.add_column("orders", sa.Column("origin_day", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "origin_day")
    op.drop_index("ix_unavailability_periods_driver", table_name="unavailability_periods")
    op.drop_index("ix_unavailability_periods_truck", table_name="unavailability_periods")
    op.drop_table("unavailability_periods")
