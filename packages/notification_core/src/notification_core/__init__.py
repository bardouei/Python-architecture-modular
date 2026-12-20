"""Email delivery and replaceable SMS and push gateways."""

import asyncio
import re
import smtplib
import ssl
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import EmailMessage
from enum import StrEnum
from typing import Protocol
from uuid import uuid4

from network_core import NetworkClient, NetworkRequest


class Channel(StrEnum):
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"


@dataclass(frozen=True)
class Notice:
    channel: Channel
    recipient: str = field(repr=False)
    text: str = field(repr=False)
    subject: str = field(default="", repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if (
            not self.recipient.strip()
            or not self.text.strip()
            or not isinstance(self.channel, Channel)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.id)
            or any(ch in self.recipient + self.subject for ch in "\r\n\x00")
        ):
            raise ValueError("Invalid notification")
        if self.channel == Channel.EMAIL:
            Address(addr_spec=self.recipient)
        if self.channel == Channel.SMS and not re.fullmatch(r"\+[1-9][0-9]{6,14}", self.recipient):
            raise ValueError("Use an international phone number")


class Sender(Protocol):
    async def send(self, notice: Notice) -> None: ...


class SMTP:
    def __init__(self, host: str, sender: str, *, username: str, password: str, port: int = 465):
        self._sender = Address(addr_spec=sender)
        self._host = host
        self._port = port
        self._username = username
        self._password = password

    def _deliver(self, notice: Notice) -> None:
        msg = EmailMessage()
        msg["From"] = self._sender
        msg["To"] = Address(addr_spec=notice.recipient)
        msg["Subject"] = notice.subject
        msg["Message-ID"] = f"<{notice.id}@{self._sender.domain}>"
        msg.set_content(notice.text)
        with smtplib.SMTP_SSL(
            self._host, self._port, context=ssl.create_default_context(), timeout=15
        ) as client:
            client.login(self._username, self._password)
            if client.send_message(msg):
                raise RuntimeError("Recipient refused")

    async def send(self, notice: Notice) -> None:
        if notice.channel != Channel.EMAIL:
            raise ValueError("Expected email")
        await asyncio.to_thread(self._deliver, notice)


@dataclass(frozen=True)
class Gateway:
    client: NetworkClient
    path: str = "/notifications"

    async def send(self, notice: Notice) -> None:
        result = await self.client.send(
            NetworkRequest.json_request(
                self.path,
                {
                    "channel": notice.channel.value,
                    "recipient": notice.recipient,
                    "subject": notice.subject,
                    "text": notice.text,
                },
                headers={"Idempotency-Key": notice.id},
            )
        )
        if not 200 <= result.status_code < 300:
            raise RuntimeError("Gateway rejected notification")


@dataclass(frozen=True)
class Receipt:
    id: str
    accepted: bool


class Router:
    def __init__(self, senders: Mapping[Channel, Sender], *, concurrency: int = 8):
        if concurrency < 1:
            raise ValueError("Expected positive concurrency")
        self._slots = asyncio.Semaphore(concurrency)
        self._senders = dict(senders)

    async def send(self, notice: Notice) -> None:
        async with self._slots:
            await self._senders[notice.channel].send(notice)

    async def batch(self, notices: Sequence[Notice]) -> list[Receipt]:
        async def deliver(item: Notice) -> Receipt:
            try:
                await self.send(item)
            except Exception:
                return Receipt(item.id, False)
            return Receipt(item.id, True)

        return list(await asyncio.gather(*(deliver(n) for n in notices)))
