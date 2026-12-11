"""tournées hors dépôt : point de départ, sans chargement, transbordement, produit à bord (addendum V2)

Revision ID: v3_tournees_hors_depot
Revises: l4_depot_stock_effacable
"""

import sqlalchemy as sa
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "v3_tournees_hors_depot"
down_revision = "l4_depot_stock_effacable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Point de départ hors dépôt (lieu de panne RP-02 / RP-03, position du camion RJ-03) ; NULL = le dépôt.
    op.add_column("trips", sa.Column("start_location", Geography("POINT", srid=4326), nullable=True))
    # Faux : ni attente ni chargement au dépôt (RP-02, reprise RP-03, produit à bord RJ-03).
    op.add_column(
        "trips", sa.Column("loads_at_depot", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    # La tournée commence par un transbordement (RP-02, durée `transfer_time_min`).
    op.add_column(
        "trips", sa.Column("transfer_at_start", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    # Produit déjà à bord au départ : [{compartment_id, product_id, planned_l}] (RJ-03, RP-02, RP-03).
    op.add_column("trips", sa.Column("on_board", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("trips", "on_board")
    op.drop_column("trips", "transfer_at_start")
    op.drop_column("trips", "loads_at_depot")
    op.drop_column("trips", "start_location")
