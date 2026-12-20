"""Eager, dependency-ordered resource graphs with two explicit lifetimes."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from base_core import ConfigurationError


class Lifetime(StrEnum):
    APPLICATION = "application"
    REQUEST = "request"


@dataclass(frozen=True, eq=False)
class Key[T]:
    name: str


class Resources:
    def __init__(self, values: dict[Key[Any], Any]):
        self._values = values
        self._closed = False

    def get[T](self, key: Key[T]) -> T:
        if self._closed or key not in self._values:
            raise ConfigurationError(f"Unavailable resource {key.name}")
        return cast(T, self._values[key])


@dataclass(frozen=True)
class _Binding:
    lifetime: Lifetime
    requires: tuple[Key[Any], ...]
    open: Callable[[Resources], AbstractAsyncContextManager[Any]]


class Container:
    def __init__(self) -> None:
        self._bindings: dict[Key[Any], _Binding] = {}

    def register[T](
        self,
        key: Key[T],
        factory: Callable[[Resources], AbstractAsyncContextManager[T]],
        *,
        lifetime: Lifetime = Lifetime.APPLICATION,
        requires: tuple[Key[Any], ...] = (),
    ) -> None:
        if key in self._bindings:
            raise ConfigurationError(f"Duplicate provider {key.name}")
        self._bindings[key] = _Binding(lifetime, requires, factory)

    def _plan(self) -> dict[Key[Any], _Binding]:
        ordered: dict[Key[Any], _Binding] = {}
        visiting: set[Key[Any]] = set()

        def visit(key: Key[Any]) -> None:
            if key in ordered:
                return
            if key in visiting:
                raise ConfigurationError(f"Circular dependency {key.name}")
            if key not in self._bindings:
                raise ConfigurationError(f"Missing provider {key.name}")
            visiting.add(key)
            provider = self._bindings[key]
            for dep in provider.requires:
                visit(dep)
                if (
                    provider.lifetime == Lifetime.APPLICATION
                    and ordered[dep].lifetime == Lifetime.REQUEST
                ):
                    raise ConfigurationError(
                        "An application provider cannot capture request resources"
                    )
            visiting.remove(key)
            ordered[key] = provider

        for key in self._bindings:
            visit(key)
        return ordered

    @asynccontextmanager
    async def start(self) -> AsyncIterator["ApplicationResources"]:
        plan = self._plan()
        app = ApplicationResources(plan)
        async with _open(plan, Lifetime.APPLICATION, app):
            yield app


@asynccontextmanager
async def _open(
    plan: dict[Key[Any], _Binding], lifetime: Lifetime, resources: Resources
) -> AsyncIterator[None]:
    try:
        async with AsyncExitStack() as stack:
            for key, provider in plan.items():
                if provider.lifetime == lifetime:
                    visible = Resources({k: resources.get(k) for k in provider.requires})
                    stack.callback(setattr, visible, "_closed", True)
                    resources._values[key] = await stack.enter_async_context(provider.open(visible))
            yield
    finally:
        resources._closed = True
        resources._values.clear()


class ApplicationResources(Resources):
    def __init__(self, plan: dict[Key[Any], _Binding]):
        super().__init__({})
        self._plan = plan

    @asynccontextmanager
    async def request(self) -> AsyncIterator[Resources]:
        if self._closed:
            raise ConfigurationError("The application has closed")
        values = Resources(self._values.copy())
        async with _open(self._plan, Lifetime.REQUEST, values):
            yield values
