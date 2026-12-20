import asyncio
import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from auth_core import Principal, Sessions
from storage_core import Database


def test_new_app_database(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path / 'app.sqlite'}"
    monkeypatch.setenv("MODULAR_MIGRATION_URL", url)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "examples/alembic.ini"))
    command.upgrade(cfg, "modular_0001")

    async def seed():
        async with Database(url) as db:
            await db.records("catalog").save("old", {"before": True})

    asyncio.run(seed())
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")
    command.check(cfg)

    async def verify():
        async with Database(url) as db:
            sessions = Sessions(
                db,
                issuer="app",
                audience="svc",
                keys={"k": secrets.token_bytes(32)},
                active_key="k",
            )
            pair = await sessions.issue(Principal("account", "one", frozenset()))
            assert (await sessions.authenticate(pair.access_token)).principal.tenant == "one"
            records = db.records("catalog")
            assert await records.fetch("old") == {"before": True}
            await records.save("item", {"id": 42})
            assert await records.fetch("item") == {"id": 42}

    asyncio.run(verify())
    command.downgrade(cfg, "base")
