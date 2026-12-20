"""Opt-in pytest fixtures. Register testing_core.fixtures in the root conftest."""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from domain_core import User

from . import Factory, ManualClock, Sandbox, sandbox, user_factory


@pytest.fixture
def modular_clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def modular_users() -> Factory[User]:
    return user_factory()


@pytest_asyncio.fixture
async def modular_sandbox() -> AsyncIterator[Sandbox]:
    async with sandbox() as box:
        yield box
