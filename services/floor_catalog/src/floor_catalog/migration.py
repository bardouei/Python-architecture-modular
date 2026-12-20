"""Versioned schema changes run explicitly, outside web worker startup."""

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from base_core import ConfigurationError
from storage_core import Database


def configuration() -> Config:
    cfg = Config()
    cfg.set_main_option(
        "script_location", str(Path(__file__).parent / "migrations").replace("%", "%%")
    )
    return cfg


async def migrate(db: Database) -> None:
    def upgrade(connection: sa.Connection) -> None:
        cfg = configuration()
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")

    async with db.engine.begin() as conn:
        await conn.run_sync(upgrade)


async def check_schema(db: Database) -> None:
    head = ScriptDirectory.from_config(configuration()).get_current_head()
    async with db.transaction() as tx:
        try:
            current = await tx.connection.scalar(
                sa.text("SELECT version_num FROM catalog_versions")
            )
        except sa.exc.ProgrammingError as exc:
            raise ConfigurationError("Run floor-catalog migrate before startup.") from exc
        except sa.exc.OperationalError as exc:
            raise ConfigurationError(
                "Check database connectivity and run floor-catalog migrate."
            ) from exc
        if not head or current != head:
            raise ConfigurationError("Run floor-catalog migrate before startup.")
