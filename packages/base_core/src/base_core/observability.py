"""Structured application events and W3C version 00 trace context."""

import json
import logging
import math
import re
import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

_TRACE = re.compile(r"00-([a-f0-9]{32})-([a-f0-9]{16})-([a-f0-9]{2})")
_PRIVATE = re.compile(
    "authorization|cookie|secret|password|token|credential|api.?key|database.?url", re.I
)


@dataclass(frozen=True, slots=True)
class Span:
    name: str
    trace_id: str
    span_id: str
    parent_id: str | None
    flags: str
    started: float = field(default_factory=perf_counter, repr=False)

    @property
    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{self.flags}"


_active: ContextVar[Span | None] = ContextVar("modular_span", default=None)


def current_span() -> Span | None:
    return _active.get()


@contextmanager
def trace(
    name: str,
    *,
    parent: str | None = None,
    report: Callable[[Span, float, bool], None] | None = None,
) -> Iterator[Span]:
    outer = current_span()
    source = parent if parent is not None else (outer.traceparent if outer else "")
    match = _TRACE.fullmatch(source)
    if match and int(match[1], 16) and int(match[2], 16):
        trace_id, parent_id, flags = match.groups()
    else:
        trace_id, parent_id, flags = secrets.token_hex(16), None, "01"
    span = Span(name, trace_id, secrets.token_hex(8), parent_id, flags)
    token = _active.set(span)
    ok = False
    try:
        yield span
        ok = True
    finally:
        _active.reset(token)
        if report:
            try:
                report(span, perf_counter() - span.started, ok)
            except Exception:
                logging.getLogger(__name__).error("Span reporter failed")


def _sanitize(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(k): "[redacted]" if _PRIVATE.search(str(k)) else _sanitize(v)
            for k, v in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [_sanitize(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return "[unsupported]"


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "fields": _sanitize(getattr(record, "fields", {})),
        }
        active = current_span()
        if active:
            event.update(trace_id=active.trace_id, span_id=active.span_id)
        return json.dumps(event, ensure_ascii=False, separators=(",", ":"))


def structured_logger(
    name: str, *, level: int = logging.INFO, stream: Any = None
) -> logging.Logger:
    """An independent logger. Creating it leaves the root logger unchanged."""
    logger = logging.Logger(name, level)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)
    return logger
