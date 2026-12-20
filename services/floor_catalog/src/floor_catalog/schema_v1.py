"""Frozen initial table definitions shared by the first migration and repositories."""

import sqlalchemy as sa

metadata = sa.MetaData()
accounts = sa.Table(
    "catalog_accounts",
    metadata,
    sa.Column("tenant", sa.String(96), primary_key=True),
    sa.Column("login", sa.String(96), primary_key=True),
    sa.Column("password_hash", sa.String(512), nullable=False),
    sa.Column("role", sa.String(16), nullable=False),
    sa.Column("active", sa.Boolean, nullable=False),
    sa.CheckConstraint("role IN ('viewer', 'editor', 'admin')"),
)
floors = sa.Table(
    "catalog_floors",
    metadata,
    sa.Column("tenant", sa.String(96), primary_key=True),
    sa.Column("id", sa.String(96), primary_key=True),
    sa.Column("name", sa.String(128), nullable=False),
    sa.Column("location", sa.String(128), nullable=False),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("latest", sa.Integer, nullable=False, server_default="0"),
    sa.Column("published", sa.Integer),
    sa.Column("archived", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.CheckConstraint("version > 0 AND latest >= 0"),
    sa.CheckConstraint("published IS NULL OR (published > 0 AND published <= latest)"),
)
sa.Index("catalog_listing", floors.c.tenant, floors.c.archived, floors.c.id)
plans = sa.Table(
    "catalog_plans",
    metadata,
    sa.Column("tenant", sa.String(96), primary_key=True),
    sa.Column("floor_id", sa.String(96), primary_key=True),
    sa.Column("revision", sa.Integer, primary_key=True),
    sa.Column("geometry", sa.JSON, nullable=False),
    sa.Column("created_by", sa.String(96), nullable=False),
    sa.Column("created_at", sa.BigInteger, nullable=False),
    sa.Column("published_by", sa.String(96)),
    sa.Column("published_at", sa.BigInteger),
    sa.ForeignKeyConstraint(["tenant", "floor_id"], ["catalog_floors.tenant", "catalog_floors.id"]),
    sa.CheckConstraint("revision > 0"),
)
