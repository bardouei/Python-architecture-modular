# DomainCore

Install `modular-domain-core` on Python 3.12 or later. It depends only on the standard library. The repository is a structural protocol. The application supplies the concrete adapter.

```python
import asyncio
from domain_core import Email, GetUserUseCaseImpl, User, UserNotFound


class Accounts:
    async def get_user(self, user_id: str) -> User:
        if user_id != "42":
            raise UserNotFound()
        return User("42", "Sample", Email(" Test@Example.com "))


user = asyncio.run(GetUserUseCaseImpl(Accounts()).execute("42"))
assert user.email.value == "test@example.com"
```

Use `User.from_dict` at a decoding boundary and `dataclasses.asdict` for JSON-compatible nested email values. Identifiers containing only whitespace are rejected before repository access. `EntityPost` is the portable post record.

## Generic contracts

Use `EntityRepository[ID, Entity]` and `UseCase[Input, Output]` as structural interfaces for your own business objects. The user and post records are optional examples. The storage layer accepts your own codecs.

## Rules and events

```python
from domain_core.events import Rule, DomainEvent

size = Rule("empty", "Size must be positive", lambda n: n > 0).and_then(
    Rule("large", "Size exceeds the limit", lambda n: n <= 100)
)
size.check(12)
event = DomainEvent(aggregate_id="catalog-42")
assert event.occurred_at.tzinfo is not None
```

Define frozen dataclass subclasses of DomainEvent for typed payloads. Register async handlers with `dispatcher.subscribe(EventType, handler)`. The return value unsubscribes that handler. EventDispatcher runs exact-type handlers in registration order and propagates errors. For committed data, pass `lambda: dispatcher.publish(event)` to the unit of work's after_commit method. Delivery is in-process. Use a transactional outbox when delivery must survive a process crash.
