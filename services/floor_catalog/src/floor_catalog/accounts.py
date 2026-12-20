"""Accounts are provisioned by a local operator. There is no public enrollment."""

import re
from enum import StrEnum

import sqlalchemy as sa
from auth_core import AccessPolicy, Account, Passwords, Principal
from auth_core.tables import sessions
from storage_core import Database

from .config import IDENTIFIER
from .schema_v1 import accounts


class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
    ADMIN = "admin"


policy = AccessPolicy(
    {
        Role.VIEWER: {"read"},
        Role.EDITOR: {"read", "edit"},
        Role.ADMIN: {"read", "edit", "manage"},
    }
)


class Directory:
    def __init__(self, db: Database):
        self.db = db

    async def lookup(self, tenant: str, login: str) -> Account | None:
        if not re.fullmatch(IDENTIFIER, tenant) or not re.fullmatch(IDENTIFIER, login):
            return None
        async with self.db.transaction() as tx:
            row = (
                await tx.connection.execute(
                    sa.select(accounts).where(
                        accounts.c.tenant == tenant, accounts.c.login == login
                    )
                )
            ).one_or_none()
        if not row:
            return None
        return Account(
            Principal(login, tenant, frozenset({row.role})), row.password_hash, row.active
        )

    async def add(self, tenant: str, login: str, role: Role, password: str) -> None:
        if not re.fullmatch(IDENTIFIER, tenant) or not re.fullmatch(IDENTIFIER, login):
            raise ValueError("Invalid tenant or login.")
        if len(password.strip()) < 12:
            raise ValueError("Use a password of at least 12 characters.")
        hashed = await Passwords().hash(password)
        try:
            async with self.db.transaction() as tx:
                await tx.connection.execute(
                    accounts.insert().values(
                        tenant=tenant,
                        login=login,
                        role=role.value,
                        active=True,
                        password_hash=hashed,
                    )
                )
        except sa.exc.IntegrityError:
            raise ValueError("Account already exists.") from None

    async def disable(self, tenant: str, login: str) -> None:
        async with self.db.transaction() as tx:
            changed = await tx.connection.execute(
                accounts.update()
                .where(accounts.c.tenant == tenant, accounts.c.login == login)
                .values(active=False)
            )
            if not changed.rowcount:
                raise ValueError("Unknown account.")
            await tx.connection.execute(
                sessions.delete().where(sessions.c.tenant == tenant, sessions.c.subject == login)
            )
