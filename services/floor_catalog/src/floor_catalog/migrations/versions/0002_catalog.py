"""Tenant-scoped logins, floor metadata and immutable plan content."""

from alembic import op
from floor_catalog.schema_v1 import metadata

revision = "catalog_0002"
down_revision = "catalog_0001"


def upgrade() -> None:
    metadata.create_all(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    metadata.drop_all(op.get_bind(), checkfirst=False)
