"""fusion des têtes de l'addendum V2 (stock, tournées hors dépôt, périodes)

Revision ID: v2_fusion
Revises: v1_stock_mouvements, v3_tournees_hors_depot, v5_periodes
"""

revision = "v2_fusion"
down_revision = ("v1_stock_mouvements", "v3_tournees_hors_depot", "v5_periodes")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
