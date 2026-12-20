"""AuthCore owns separate tables and never modifies a consumer's identity schema."""

from hashlib import sha256

from sqlalchemy import JSON, BigInteger, Column, Index, MetaData, String, Table
from storage_core import Database

metadata = MetaData()
sessions = Table(
    "modular_sessions",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("subject", String(160), nullable=False),
    Column("tenant", String(160), nullable=False),
    Column("roles", JSON, nullable=False),
    Column("refresh_digest", String(64), unique=True, nullable=False),
    Column("expires", BigInteger, nullable=False, index=True),
)
Index("modular_session_account", sessions.c.tenant, sessions.c.subject)
challenges = Table(
    "modular_oauth_challenges",
    metadata,
    Column("digest", String(64), primary_key=True),
    Column("binding", String(64), nullable=False),
    Column("verifier", String(128), nullable=False),
    Column("expires", BigInteger, nullable=False, index=True),
)


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


async def create_auth_schema(database: Database) -> None:
    async with database.engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
