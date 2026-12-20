import json
from unittest.mock import MagicMock

import pytest
from network_core import NetworkResponse
from notification_core import SMTP, Channel, Gateway, Notice, Router


async def test_delivery(monkeypatch):
    delivered = []

    class Client:
        async def send(self, request):
            delivered.append((request.headers["Idempotency-Key"], json.loads(request.content)))
            return NetworkResponse(202 if len(delivered) == 1 else 503, b"")

    fake = MagicMock()
    server = fake.return_value.__enter__.return_value
    server.send_message.return_value = {}
    monkeypatch.setattr("smtplib.SMTP_SSL", fake)
    smtp = SMTP("smtp.invalid", "sender@example.invalid", username="test", password="sample")
    gateway = Gateway(Client())
    router = Router(
        {Channel.EMAIL: smtp, Channel.SMS: gateway, Channel.PUSH: gateway}, concurrency=1
    )
    items = [
        Notice(Channel.EMAIL, "team@example.invalid", "sample", "Status"),
        Notice(Channel.SMS, "+12025550123", "hello"),
        Notice(Channel.PUSH, "device", "update"),
    ]
    assert [r.accepted for r in await router.batch(items)] == [True, True, False]
    assert delivered[0][0] == items[1].id and delivered[1][1]["channel"] == "push"
    assert server.send_message.call_args.args[0]["Subject"] == "Status"
    assert "device" not in repr(items[2])
    server.send_message.return_value = {"failed": 1}
    with pytest.raises(RuntimeError):
        await smtp.send(items[0])
    with pytest.raises(ValueError):
        await smtp.send(items[1])
    for fail in (
        lambda: Router({}, concurrency=0),
        lambda: Notice(Channel.SMS, "bad", "x"),
        lambda: Notice(Channel.PUSH, "a", "x", "a\nb"),
    ):
        with pytest.raises(ValueError):
            fail()
