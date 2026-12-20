"""Create the portable records table in a new database."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "modular_0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "modular_records",
        sa.Column("namespace", sa.String(160), primary_key=True),
        sa.Column("record_id", sa.String(256), primary_key=True),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("modular_records")
