# TestingCore

Install `modular-testing-core` in the test environment. It provides deterministic factories, a manual clock, memory-only credentials, strict network expectations, an isolated SQLite sandbox and an ASGI client with lifespan handling.

```python
import asyncio
from app_dependencies import current
from network_core import NetworkRequest
from testing_core import sandbox, user_factory


async def main():
    async with sandbox() as box:
        user = user_factory().one()
        box.users.rows[user.id] = user
        assert await current().get_user().execute(user.id) == user
        request = NetworkRequest("/posts")
        box.network.expect_json(request, {"count": 2})
        assert (await current().network.send(request)).json() == {"count": 2}


asyncio.run(main())
```

To enable fixtures, put `pytest_plugins = ["testing_core.fixtures"]` in the consumer's root conftest.py. The optional fixtures are modular_sandbox, modular_users and modular_clock. Use the sandbox's own clock for its cache. Each sandbox verifies unconsumed network expectations on successful exit. Mock traffic matches the entire request in order.

Use `async with api_client(app) as client` to execute an ASGI application in-process. The helper manages startup and shutdown. It does not intercept unrelated network calls made by your application. Provide explicit fake adapters for external services. Keep this distribution out of production images.
