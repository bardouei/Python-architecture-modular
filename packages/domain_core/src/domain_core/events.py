"""Typed business rules and in-process domain events."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

from . import DomainError


class RuleViolation(DomainError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class Rule[T]:
    code: str
    message: str
    accepts: Callable[[T], bool]

    def check(self, value: T) -> None:
        if not self.accepts(value):
            raise RuleViolation(self.code, self.message)

    def and_then(self, other: "Rule[T]") -> "Policy[T]":
        return Policy((self, other))


@dataclass(frozen=True, slots=True)
class Policy[T]:
    rules: tuple[Rule[T], ...]

    def check(self, value: T) -> None:
        for rule in self.rules:
            rule.check(value)


@dataclass(frozen=True, slots=True, kw_only=True)
class DomainEvent:
    aggregate_id: str
    event_id: UUID = field(default_factory=uuid4)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if not self.aggregate_id.strip() or self.occurred_at.utcoffset() is None:
            raise DomainError("An event needs an aggregate ID and an aware timestamp")


class EventDispatcher:
    """Dispatch to exact event types in registration order. Propagate handler failures."""

    def __init__(self) -> None:
        self._handlers: dict[type[DomainEvent], list[Callable[[DomainEvent], Awaitable[None]]]] = {}

    def subscribe[E: DomainEvent](
        self, kind: type[E], handler: Callable[[E], Awaitable[None]]
    ) -> Callable[[], None]:
        handlers = self._handlers.setdefault(kind, [])
        adapter = cast(Callable[[DomainEvent], Awaitable[None]], handler)
        handlers.append(adapter)

        def remove() -> None:
            if adapter in handlers:
                handlers.remove(adapter)

        return remove

    async def publish(self, *events: DomainEvent) -> None:
        for event in events:
            for handler in tuple(self._handlers.get(type(event), [])):
                await handler(event)
