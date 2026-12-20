"""Small, framework-independent building blocks."""

import logging
import os
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
from enum import StrEnum
from threading import Lock


class CoreError(Exception):
    """Technical failure at an application boundary."""


class ConfigurationError(CoreError):
    pass


class AppEnvironment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"

    @property
    def is_production(self) -> bool:
        return self is self.PRODUCTION

    @property
    def enables_verbose_logging(self) -> bool:
        return not self.is_production

    @classmethod
    def from_env(cls, key: str = "APP_ENV") -> "AppEnvironment":
        try:
            return cls(os.getenv(key, "development").strip().lower())
        except ValueError:
            raise ConfigurationError(f"Invalid environment in {key}") from None


class Logger:
    """Lazy messages. The host owns handlers, formatting and routing."""

    def __init__(
        self,
        subsystem: str,
        category: str,
        minimum_level: int = logging.INFO,
        *,
        destination: Callable[[logging.LogRecord], None] | None = None,
    ) -> None:
        self._logger = logging.getLogger(f"{subsystem}.{category}")
        self._minimum = minimum_level
        self._destination = destination

    def log(self, level: int, message: str | Callable[[], str]) -> None:
        if level < self._minimum or (
            self._destination is None and not self._logger.isEnabledFor(level)
        ):
            return
        text = message() if callable(message) else message
        if self._destination is None:
            self._logger.log(level, text, stacklevel=2)
        else:
            filename, lineno, fn, _ = self._logger.findCaller(stacklevel=2)
            self._destination(
                self._logger.makeRecord(
                    self._logger.name, level, filename, lineno, text, (), None, fn
                )
            )


class LockIsolated[T]:
    """Copyable synchronous state. Never await inside the update function."""

    def __init__(self, value: T) -> None:
        self._value = deepcopy(value)
        self._lock = Lock()

    def update(self, transform: Callable[[T], T]) -> T:
        with self._lock:
            next_value = transform(deepcopy(self._value))
            self._value = deepcopy(next_value)
            return next_value

    def snapshot(self) -> T:
        with self._lock:
            return deepcopy(self._value)


def safe_get[T](values: Sequence[T], index: int) -> T | None:
    return values[index] if 0 <= index < len(values) else None


def now_timestamp() -> float:
    return datetime.now(UTC).timestamp()


class Configuration:
    """Snapshot of prefixed application settings with validated conversions."""

    def __init__(self, prefix: str = "", source: Mapping[str, str] | None = None) -> None:
        self._prefix = prefix
        self._values = dict(os.environ if source is None else source)

    def get(self, name: str, default: str | None = None) -> str:
        key = self._prefix + name
        value = self._values.get(key, default)
        if value is None or not value.strip():
            raise ConfigurationError(f"Missing setting {key}")
        return value

    def integer(
        self,
        name: str,
        *,
        default: int | None = None,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> int:
        raw = self.get(name, None if default is None else str(default))
        try:
            value = int(raw)
        except ValueError:
            raise ConfigurationError(f"Expected an integer for {name}") from None
        if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
            raise ConfigurationError(f"Out of range setting {name}")
        return value

    def boolean(self, name: str, *, default: bool | None = None) -> bool:
        value = self.get(name, None if default is None else str(default)).strip().casefold()
        if value not in {"true", "false", "1", "0", "yes", "no"}:
            raise ConfigurationError(f"Invalid boolean setting {name}")
        return value in {"true", "1", "yes"}
