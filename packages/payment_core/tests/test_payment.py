import hashlib
import hmac
import json
import secrets
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import stripe
from payment_core import Billing, Order, StripeGateway


async def test_checkout_and_events(modular_sandbox):
    key = secrets.token_hex(24)
    client = MagicMock()
    api = client.v1
    api.checkout.sessions.create.return_value = SimpleNamespace(
        url="https://pay.invalid/session", id="cs_1", livemode=False
    )
    gateway = StripeGateway(
        client, key, success_url="https://app.invalid/ok", cancel_url="https://app.invalid/cancel"
    )
    billing = Billing(modular_sandbox.database, gateway)
    await billing.initialize()
    for mode in ("payment", "subscription"):
        assert (await gateway.checkout(Order("a", mode, "cus_1", "price_1", mode))).id == "cs_1"
        request = api.checkout.sessions.create.call_args
        assert request.kwargs["options"]["idempotency_key"] == "checkout:a:" + mode
        assert ("subscription_data" in request.args[0]) == (mode == "subscription")

    def signed(
        identifier,
        created=12,
        status="active",
        kind="customer.subscription.updated",
        live=False,
        tagged=True,
    ):
        data = {
            "id": identifier,
            "created": created,
            "object": "event",
            "type": kind,
            "livemode": live,
            "data": {
                "object": {
                    "id": "sub_1",
                    "object": "subscription",
                    "metadata": {"tenant": "a", "reference": "order"} if tagged else {},
                    "status": status,
                    "customer": "cus_1",
                    "payment_status": "paid",
                }
            },
        }
        raw = json.dumps(data).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(
            key.encode(), timestamp.encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
        return raw, f"t={timestamp},v1={signature}"

    assert await billing.webhook(*signed("evt_1"))
    assert not await billing.webhook(*signed("evt_1"))
    assert not await billing.webhook(*signed("evt_2", 10, "past_due"))
    assert (await billing.get("a", "subscription", "sub_1")).status == "active"
    assert not await billing.get("other", "subscription", "sub_1")
    assert await billing.webhook(*signed("evt_3", kind="checkout.session.completed"))
    assert not await billing.webhook(*signed("evt_4", kind="customer.created"))
    with pytest.raises(stripe.SignatureVerificationError):
        await billing.webhook(signed("evt_5")[0], "invalid")
    with pytest.raises(ValueError):
        await billing.webhook(*signed("evt_6", live=True))
    with pytest.raises(PermissionError):
        await billing.cancel_at_period_end("a", "wrong", "sub_1")
    await billing.cancel_at_period_end("a", "cus_1", "sub_1")
    api.subscriptions.update.assert_called_once_with("sub_1", {"cancel_at_period_end": True})
    with pytest.raises(ValueError):
        Order("", "example", "customer", "price", "payment")
    with pytest.raises(ValueError):
        Order("a", "example", "customer", "price", "other")

    assert not await billing.webhook(*signed("evt_7", tagged=False))
    with pytest.raises(ValueError):
        StripeGateway(
            client, key, success_url="http://bad.invalid", cancel_url="http://bad.invalid"
        )
    api.checkout.sessions.create.return_value.url = None
    with pytest.raises(ValueError):
        await gateway.checkout(Order("a", "missing", "cus_1", "price_1", "payment"))
