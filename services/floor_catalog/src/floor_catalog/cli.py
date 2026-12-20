"""Operator commands. Never pass a password or signing key as a CLI argument."""

import argparse
import asyncio
import getpass

import uvicorn
from base_core import ConfigurationError
from sqlalchemy.exc import SQLAlchemyError
from storage_core import Database

from .accounts import Directory, Role
from .api import build
from .config import Config, database_url
from .migration import check_schema, migrate
from .smoke import smoke


async def run(args: argparse.Namespace) -> None:
    async with Database(database_url()) as db:
        if args.command == "migrate":
            await migrate(db)
            print("Database is up to date.")
            return
        await check_schema(db)
        directory = Directory(db)
        if args.command == "add-user":
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Confirm password: "):
                raise ValueError("Passwords differ.")
            await directory.add(args.tenant, args.login, Role(args.role), password)
            print("Account created.")
        else:
            await directory.disable(args.tenant, args.login)
            print("Account disabled and sessions revoked.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="floor-catalog")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="Apply schema upgrades to a dedicated database.")
    commands.add_parser("smoke", help="Run an isolated loopback test and exit.")
    add = commands.add_parser("add-user")
    disable = commands.add_parser("disable-user")
    for cmd in (add, disable):
        cmd.add_argument("--tenant", required=True)
        cmd.add_argument("--login", required=True)
    add.add_argument("--role", required=True, choices=list(Role))
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.command == "smoke":
            asyncio.run(smoke())
        elif args.command == "serve":
            uvicorn.run(
                build(Config.load()),
                host=args.host,
                port=args.port,
                proxy_headers=False,
                access_log=False,
            )
        else:
            asyncio.run(run(args))
    except (ValueError, ConfigurationError) as error:
        parser.error(str(error))
    except (SQLAlchemyError, OSError):
        parser.error("Database operation failed. Check connectivity and schema.")


if __name__ == "__main__":
    main()
