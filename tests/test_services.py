"""Use verified tenant membership and concurrent event ingestion on both engines."""

import asyncio
import os
from uuid import uuid4

import pytest
from auth_core import AccessPolicy, Forbidden, Principal
from payment_core import Billing, Update
from storage_core import Database
from tenant_core import Directory


@pytest.mark.parametrize(
    "backend", ["sqlite", pytest.param("postgres", marks=pytest.mark.integration)]
)
async def test_organization_billing(backend, tmp_path):
    url = f"sqlite:///{tmp_path / 'service.sqlite'}"
    if backend == "postgres" and not (url := os.getenv("MODULAR_TEST_POSTGRES")):
        pytest.skip("Set MODULAR_TEST_POSTGRES")
    org = uuid4().hex
    async with Database(url) as db:
        directory = Directory(db, {"reader"})
        await directory.initialize()
        await directory.provision(org, "Team", "manager")
        owner = Principal("manager", org, frozenset())
        user = Principal("employee", org, frozenset())
        await directory.membership(owner, user.subject, "reader")
        policy = AccessPolicy({"owner": {"billing"}, "reader": {"read"}})
        verified = await directory.authorize(owner, org, policy, "billing")
        with pytest.raises(Forbidden):
            await directory.authorize(user, org, policy, "billing")

        class VerifiedGateway:
            def verify(self, body, signature):
                return Update(org, 1, org, "order", "customer", "checkout", "session", "paid")

        service = Billing(db, VerifiedGateway())
        await service.initialize()
        results = await asyncio.gather(*(service.webhook(b"fixture", "test") for _ in range(3)))
        assert results.count(True) == 1
        assert (await service.get(verified.tenant, "checkout", "session")).status == "paid"
        assert await service.get(org + "-other", "checkout", "session") is None
