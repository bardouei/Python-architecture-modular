"""Hosted payment and subscription checkout with a tenant-scoped SQL projection."""

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from storage_core import Database

type Mode = Literal["payment", "subscription"]


def _id(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value):
        raise ValueError("Invalid billing identifier")
    return value


@dataclass(frozen=True)
class Order:
    tenant: str
    reference: str
    customer: str
    price: str
    mode: Mode

    def __post_init__(self) -> None:
        for value in (self.tenant, self.reference, self.customer, self.price):
            _id(value)
        if self.mode not in {"payment", "subscription"}:
            raise ValueError("Invalid checkout mode")


@dataclass(frozen=True)
class Checkout:
    id: str
    url: str = field(repr=False)


@dataclass(frozen=True)
class Update:
    event: str
    created: int
    tenant: str
    reference: str
    customer: str
    kind: str
    resource: str
    status: str
    cancel_at_end: bool = False


class Gateway(Protocol):
    async def checkout(self, order: Order) -> Checkout: ...
    async def cancel(self, subscription: str) -> None: ...
    def verify(self, body: bytes, signature: str) -> Update | None: ...


class StripeGateway:
    """Inject a StripeClient. Price and customer IDs must come from trusted application state."""

    def __init__(
        self, client: Any, secret: str, *, success_url: str, cancel_url: str, live: bool = False
    ):
        if not secret.strip() or any(
            urlsplit(url).scheme != "https" or not urlsplit(url).hostname
            for url in (success_url, cancel_url)
        ):
            raise ValueError("Provide a webhook secret and HTTPS return URLs")
        self._api = client.v1
        self._secret = secret
        self._success = success_url
        self._cancel = cancel_url
        self._live = live

    async def checkout(self, order: Order) -> Checkout:
        tags = {"tenant": order.tenant, "reference": order.reference}
        params: dict[str, Any] = {
            "mode": order.mode,
            "customer": order.customer,
            "metadata": tags,
            "line_items": [{"price": order.price, "quantity": 1}],
            "success_url": self._success,
            "cancel_url": self._cancel,
        }
        if order.mode == "subscription":
            params["subscription_data"] = {"metadata": tags}
        session = await asyncio.to_thread(
            self._api.checkout.sessions.create,
            params,
            options={"idempotency_key": f"checkout:{order.tenant}:{order.reference}"},
        )
        if session.livemode != self._live or not session.url:
            raise ValueError("Unexpected checkout session")
        return Checkout(session.id, session.url)

    async def cancel(self, subscription: str) -> None:
        await asyncio.to_thread(
            self._api.subscriptions.update, _id(subscription), {"cancel_at_period_end": True}
        )

    def verify(self, body: bytes, signature: str) -> Update | None:
        import stripe

        event = stripe.Webhook.construct_event(body, signature, self._secret)
        if event.livemode != self._live:
            raise ValueError("Unexpected event mode")
        row = event.data.object.to_dict()
        if event.type in {
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
            "checkout.session.async_payment_failed",
            "checkout.session.expired",
        }:
            kind = "checkout"
            status = {
                "checkout.session.async_payment_failed": "failed",
                "checkout.session.expired": "expired",
            }.get(event.type, row["payment_status"])
        elif event.type in {
            "customer.subscription.created",
            "customer.subscription.updated",
            "customer.subscription.deleted",
        }:
            kind = "subscription"
            status = row["status"]
        else:
            return None
        tags = row.get("metadata") or {}
        if not tags.get("tenant") or not tags.get("reference"):
            return None
        return Update(
            event.id,
            event.created,
            _id(tags["tenant"]),
            _id(tags["reference"]),
            _id(row["customer"]),
            kind,
            _id(row["id"]),
            status,
            bool(row.get("cancel_at_period_end", False)),
        )


metadata = sa.MetaData()
billing = sa.Table(
    "modular_billing",
    metadata,
    sa.Column("tenant", sa.String(100), primary_key=True),
    sa.Column("kind", sa.String(24), primary_key=True),
    sa.Column("resource", sa.String(100), primary_key=True),
    sa.Column("customer", sa.String(100), nullable=False),
    sa.Column("reference", sa.String(100), nullable=False),
    sa.Column("event", sa.String(128), nullable=False),
    sa.Column("created", sa.BigInteger, nullable=False),
    sa.Column("status", sa.String(64), nullable=False),
    sa.Column("cancel_at_end", sa.Boolean, nullable=False),
)
seen = sa.Table(
    "modular_billing_receipts", metadata, sa.Column("event", sa.String(128), primary_key=True)
)


class Billing:
    def __init__(self, db: Database, provider: Gateway):
        self.db = db
        self.provider = provider

    async def initialize(self) -> None:
        async with self.db.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)

    async def webhook(self, body: bytes, signature: str) -> bool:
        item = self.provider.verify(body, signature)
        if item is None:
            return False
        async with self.db.transaction() as tx:
            insert = pg_insert if tx.connection.dialect.name == "postgresql" else sqlite_insert
            accepted = await tx.connection.scalar(
                insert(seen)
                .values(event=item.event)
                .on_conflict_do_nothing()
                .returning(seen.c.event)
            )
            if accepted is None:
                return False
            stmt = insert(billing).values(
                tenant=item.tenant,
                reference=item.reference,
                event=item.event,
                created=item.created,
                kind=item.kind,
                resource=item.resource,
                customer=item.customer,
                status=item.status,
                cancel_at_end=item.cancel_at_end,
            )
            c = billing.c
            result = await tx.connection.execute(
                stmt.on_conflict_do_update(
                    index_elements=[c.tenant, c.kind, c.resource],
                    set_={
                        "event": item.event,
                        "status": item.status,
                        "created": item.created,
                        "cancel_at_end": item.cancel_at_end,
                    },
                    where=sa.and_(
                        c.created <= item.created,
                        c.customer == item.customer,
                        c.reference == item.reference,
                    ),
                )
            )
            return bool(result.rowcount)

    async def get(self, tenant: str, kind: str, resource: str) -> Update | None:
        async with self.db.transaction() as tx:
            row = (
                (
                    await tx.connection.execute(
                        sa.select(billing).filter_by(tenant=tenant, kind=kind, resource=resource)
                    )
                )
                .mappings()
                .one_or_none()
            )
        return Update(**row) if row else None

    async def cancel_at_period_end(self, tenant: str, customer: str, subscription: str) -> None:
        item = await self.get(tenant, "subscription", subscription)
        if item is None or item.customer != customer:
            raise PermissionError("Subscription unavailable")
        if not item.cancel_at_end and item.status != "canceled":
            await self.provider.cancel(subscription)
