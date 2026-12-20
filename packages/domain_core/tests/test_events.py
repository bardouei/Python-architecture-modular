from dataclasses import dataclass

import pytest
from domain_core import DomainError
from domain_core.events import DomainEvent, EventDispatcher, Rule, RuleViolation


@dataclass(frozen=True)
class Reported(DomainEvent):
    count: int


async def test_typed_events_and_rules():
    valid = Rule("positive", "Must be positive", lambda x: x > 0).and_then(
        Rule("limit", "At most ten", lambda x: x <= 10)
    )
    valid.check(2)
    for value, code in [(0, "positive"), (11, "limit")]:
        with pytest.raises(RuleViolation) as err:
            valid.check(value)
        assert err.value.code == code
    bus = EventDispatcher()
    received = []

    async def handle(event):
        received.append(event)

    remove = bus.subscribe(Reported, handle)
    item = Reported(3, aggregate_id="report")
    await bus.publish(DomainEvent(aggregate_id="another"), item)
    remove()
    await bus.publish(item)
    assert received == [item]
    with pytest.raises(DomainError):
        DomainEvent(aggregate_id=" ")
