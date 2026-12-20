"""Store session digests and short-lived OAuth authorization challenges."""

import sqlalchemy as sa
from alembic import op

revision = "modular_0002"
down_revision = "modular_0001"


def upgrade() -> None:
    op.create_table(
        "modular_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("subject", sa.String(160), nullable=False),
        sa.Column("tenant", sa.String(160), nullable=False),
        sa.Column("roles", sa.JSON(), nullable=False),
        sa.Column("refresh_digest", sa.String(64), unique=True, nullable=False),
        sa.Column("expires", sa.BigInteger(), nullable=False),
    )
    op.create_index("modular_session_account", "modular_sessions", ["tenant", "subject"])
    op.create_index("ix_modular_sessions_expires", "modular_sessions", ["expires"])
    op.create_table(
        "modular_oauth_challenges",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("binding", sa.String(64), nullable=False),
        sa.Column("verifier", sa.String(128), nullable=False),
        sa.Column("expires", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_modular_oauth_challenges_expires", "modular_oauth_challenges", ["expires"])


def downgrade() -> None:
    op.drop_table("modular_oauth_challenges")
    op.drop_table("modular_sessions")
