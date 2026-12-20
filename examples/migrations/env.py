"""Explicit example migrations for a dedicated application database."""

import asyncio
import os

from alembic import context
from auth_core import metadata as auth_metadata
from sqlalchemy.engine import Connection
from storage_core import Database, metadata


def upgrade_connection(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=[metadata, auth_metadata],
        version_table="modular_versions",
    )
    with context.begin_transaction():
        context.run_migrations()


async def run() -> None:
    async with (
        Database(os.environ["MODULAR_MIGRATION_URL"]) as database,
        database.engine.connect() as conn,
    ):
        await conn.run_sync(upgrade_connection)


asyncio.run(run())
