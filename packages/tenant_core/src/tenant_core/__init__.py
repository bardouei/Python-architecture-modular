"""Tenant lifecycle and database-backed authorization for verified identities."""

from dataclasses import dataclass

import sqlalchemy as sa
from auth_core import AccessPolicy, Forbidden, Principal
from sqlalchemy.ext.asyncio import AsyncConnection
from storage_core import Database

metadata = sa.MetaData()
tenants = sa.Table(
    "modular_tenants",
    metadata,
    sa.Column("id", sa.String(160), primary_key=True),
    sa.Column("name", sa.String(160), nullable=False),
    sa.Column("owner", sa.String(160), nullable=False),
    sa.Column("active", sa.Boolean, nullable=False),
)
members = sa.Table(
    "modular_members",
    metadata,
    sa.Column("tenant", sa.String(160), sa.ForeignKey(tenants.c.id), primary_key=True),
    sa.Column("subject", sa.String(160), primary_key=True),
    sa.Column("role", sa.String(96), nullable=False),
)


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str
    owner: str
    active: bool


def _text(value: str, limit: int = 160) -> str:
    if not value.strip() or len(value) > limit or "\x00" in value:
        raise ValueError("Invalid tenant or member field")
    return value


class Directory:
    def __init__(self, db: Database, roles: set[str]):
        self.db = db
        self.roles = frozenset(_text(role, 96) for role in roles)
        if "owner" in roles:
            raise ValueError("The owner role is reserved")

    async def initialize(self) -> None:
        async with self.db.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)

    async def provision(self, tenant: str, name: str, owner: str) -> Tenant:
        """Trusted provisioning command. The host chooses the unique tenant identifier."""
        item = Tenant(_text(tenant), _text(name), _text(owner), True)
        async with self.db.transaction() as tx:
            await tx.connection.execute(
                tenants.insert().values(id=tenant, name=name, owner=owner, active=True)
            )
            await tx.connection.execute(
                members.insert().values(tenant=tenant, subject=owner, role="owner")
            )
        return item

    async def _owned(self, conn: AsyncConnection, actor: Principal) -> None:
        found = await conn.scalar(
            sa.select(tenants.c.id)
            .where(
                tenants.c.id == actor.tenant,
                tenants.c.owner == actor.subject,
                tenants.c.active.is_(True),
            )
            .with_for_update()
        )
        if found is None:
            raise Forbidden("Active tenant owner required")

    async def membership(self, actor: Principal, subject: str, role: str | None) -> None:
        """Grant or change a role. Passing None revokes the membership."""
        if subject == actor.subject or (role is not None and role not in self.roles):
            raise ValueError("Invalid target or role")
        async with self.db.transaction() as tx:
            await self._owned(tx.connection, actor)
            key = {"tenant": actor.tenant, "subject": _text(subject)}
            await tx.connection.execute(members.delete().filter_by(**key))
            if role is not None:
                await tx.connection.execute(members.insert().values(**key, role=role))

    async def set_active(self, tenant: str, active: bool) -> None:
        """Trusted platform operation, outside tenant-level permissions."""
        async with self.db.transaction() as tx:
            result = await tx.connection.execute(
                tenants.update().where(tenants.c.id == tenant).values(active=active)
            )
            if not result.rowcount:
                raise KeyError(tenant)

    async def authorize(
        self, actor: Principal, tenant: str, policy: AccessPolicy, permission: str
    ) -> Principal:
        if actor.tenant != tenant:
            raise Forbidden("Tenant mismatch")
        query = (
            sa.select(members.c.role)
            .join(tenants)
            .where(
                members.c.tenant == tenant,
                members.c.subject == actor.subject,
                tenants.c.active.is_(True),
            )
        )
        async with self.db.transaction() as tx:
            role = await tx.connection.scalar(query)
        if role is None:
            raise Forbidden("Inactive membership")
        effective = Principal(actor.subject, tenant, frozenset({role}))
        policy.require(effective, permission, tenant=tenant)
        return effective

    async def roster(self, actor: Principal) -> dict[str, str]:
        async with self.db.transaction() as tx:
            await self._owned(tx.connection, actor)
            rows = await tx.connection.execute(
                sa.select(members.c.subject, members.c.role).where(members.c.tenant == actor.tenant)
            )
            return {row.subject: row.role for row in rows}
