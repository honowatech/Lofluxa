"""tournées hors dépôt (pannes RP-02, RP-03) : point de départ et chargement au dépôt

Revision ID: v4_tournee_hors_depot
Revises: l4_depot_stock_effacable

Lot V4 (addendum V2, §5). Une tournée de transbordement (RP-02) ou reprise après dépannage (RP-03)
part du lieu de la panne (RP-05) sans passer au dépôt : `TripD.start_location` et
`TripD.loads_at_depot` doivent survivre au recontrôle et aux nouvelles versions.
"""

import sqlalchemy as sa

from alembic import op

revision = "v4_tournee_hors_depot"
down_revision = "l4_depot_stock_effacable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("start_lat", sa.Float(), nullable=True))
    op.add_column("trips", sa.Column("start_lon", sa.Float(), nullable=True))
    op.add_column(
        "trips", sa.Column("loads_at_depot", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    op.drop_column("trips", "loads_at_depot")
    op.drop_column("trips", "start_lon")
    op.drop_column("trips", "start_lat")
