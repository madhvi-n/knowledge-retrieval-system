"""Keep a running summary of the turns older than the memory window

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("summary", sa.Text(), nullable=True))
    op.add_column(
        "conversations", sa.Column("summarised_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.alter_column("conversations", "summarised_count", server_default=None)


def downgrade() -> None:
    op.drop_column("conversations", "summarised_count")
    op.drop_column("conversations", "summary")
