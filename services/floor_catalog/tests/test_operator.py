"""Test configuration, operator commands and the installed server entry point."""

import secrets
import sys
from unittest.mock import Mock

import pytest
import sqlalchemy as sa
from base_core import AppEnvironment, ConfigurationError
from floor_catalog import cli
from floor_catalog.accounts import Directory, Role
from floor_catalog.api import build
from floor_catalog.config import Config, Source
from floor_catalog.migration import check_schema, configuration, migrate
from storage_core import Database
from testing_core import api_client


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in (
        "CATALOG_SOURCE_ORIGIN",
        "CATALOG_SOURCE_TENANT",
        "CATALOG_SOURCE_TOKEN",
        "CATALOG_DATABASE_URL",
        "CATALOG_SIGNING_KEY",
        "APP_ENV",
    ):
        monkeypatch.delenv(name, raising=False)
    return f"sqlite:///{tmp_path / 'service.sqlite'}"


def test_invalid_config(monkeypatch, env):
    with pytest.raises(ConfigurationError):
        Config.load()
    monkeypatch.setenv("CATALOG_DATABASE_URL", env)
    for value in ("", "zz", "1234"):
        monkeypatch.setenv("CATALOG_SIGNING_KEY", value)
        with pytest.raises(ConfigurationError):
            Config.load()
    monkeypatch.setenv("CATALOG_SIGNING_KEY", secrets.token_hex(32))
    monkeypatch.setenv("CATALOG_SOURCE_TENANT", "sample")
    with pytest.raises(ConfigurationError):
        Config.load()
    for origin in ("http://example.org", "https://a@b", "https://example.org/path"):
        with pytest.raises(ConfigurationError):
            Source(origin, "sample", "token")


def test_commands(monkeypatch, env, capsys):
    monkeypatch.setenv("CATALOG_DATABASE_URL", env)
    monkeypatch.setenv("CATALOG_SIGNING_KEY", secrets.token_hex(32))
    secret = secrets.token_urlsafe(20)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["floor-catalog", *args])
        cli.main()

    def error(*args):
        with pytest.raises(SystemExit) as exc:
            invoke(*args)
        assert exc.value.code == 2

    args = ["--tenant", "org", "--login", "local"]
    add = ["add-user", *args, "--role", "admin"]
    error("disable-user", *args)
    invoke("migrate")
    error("disable-user", *args)
    monkeypatch.setattr(cli.getpass, "getpass", Mock(side_effect=[secret, "other"]))
    error(*add)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: secret)
    invoke(*add)
    error(*add)
    invoke("disable-user", *args)
    run = Mock()
    monkeypatch.setattr(cli.uvicorn, "run", run)
    invoke("serve")
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    monkeypatch.setenv("CATALOG_DATABASE_URL", env + "/missing/db.sqlite")
    error("migrate")
    captured = capsys.readouterr()
    assert secret not in captured.out + captured.err


async def test_migrations_and_configuration(env, monkeypatch):
    from alembic import command

    monkeypatch.setenv("CATALOG_DATABASE_URL", env)
    monkeypatch.setenv("CATALOG_SIGNING_KEY", secrets.token_hex(32))
    monkeypatch.setenv("CATALOG_SOURCE_ORIGIN", "https://source.invalid")
    monkeypatch.setenv("CATALOG_SOURCE_TENANT", "org")
    monkeypatch.setenv("CATALOG_SOURCE_TOKEN", secrets.token_hex(16))
    monkeypatch.setenv("APP_ENV", "production")
    config = Config.load()
    assert config.environment == AppEnvironment.PRODUCTION
    assert config.source.token not in repr(config)
    assert config.key.hex() not in repr(config)
    assert env not in repr(config)

    def downgrade(conn):
        cfg = configuration()
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")

    async with Database(env) as db:
        with pytest.raises(ConfigurationError):
            await check_schema(db)
        await migrate(db)
        for login, password in (("bad!", secrets.token_hex(16)), ("valid", "short")):
            with pytest.raises(ValueError):
                await Directory(db).add("org", login, Role.ADMIN, password)
        async with api_client(build(config)) as client:
            assert (await client.get("/openapi.json")).status_code == 404
            async with db.engine.begin() as conn:
                await conn.run_sync(downgrade)
            assert (await client.get("/health/live")).status_code == 200
            assert (await client.get("/health/ready")).status_code == 503
        with pytest.raises(ConfigurationError):
            await check_schema(db)
        await migrate(db)
        async with db.transaction() as tx:
            names = await tx.connection.run_sync(lambda conn: sa.inspect(conn).get_table_names())
        assert set(names) == {
            "catalog_versions",
            "modular_sessions",
            "modular_oauth_challenges",
            "catalog_accounts",
            "catalog_floors",
            "catalog_plans",
        }


def test_smoke(monkeypatch, env, capsys):
    monkeypatch.setenv("CATALOG_DATABASE_URL", "invalid://ignored")
    monkeypatch.setattr(sys, "argv", ["floor-catalog", "smoke"])
    cli.main()
    assert "smoke test passed" in capsys.readouterr().out


async def test_snapshot_size():
    import httpx
    from floor_catalog.exchange import check_size
    from network_core import NetworkError

    await check_size(httpx.Response(200, content=b"{}"))
    for headers in (
        {"content-length": "1048577"},
        {"transfer-encoding": "chunked"},
        {"content-encoding": "gzip"},
    ):
        with pytest.raises(NetworkError):
            await check_size(httpx.Response(200, headers=headers))
