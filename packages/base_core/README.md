# BaseCore

Import `base_core` from the `modular-base-core` distribution on Python 3.12 or later. It has no runtime dependencies.

```python
import logging
from base_core import AppEnvironment, Logger, LockIsolated

environment = AppEnvironment.from_env()
counter = LockIsolated(0)
counter.update(lambda n: n + 1)
logger = Logger("example", "requests")
logger.log(logging.INFO, lambda: f"Requests handled = {counter.snapshot()}")
```

The host configures standard logging handlers. Pass a callable such as `records.append` as the logger's `destination` to capture LogRecord objects. Lazy messages are evaluated only for enabled levels. Keep credentials and personal data out of messages.

`APP_ENV` accepts development (default), staging and production. Invalid settings raise `ConfigurationError`. The library reads no files on import.

Use `LockIsolated` with small deep-copyable values. The synchronous update takes and returns a value under a non-reentrant lock. Keep I/O, recursive access and suspension outside the update. For async-only state use an asyncio lock in the owning component. `safe_get` rejects negative and out-of-bounds indices. `now_timestamp` returns UTC epoch seconds.

## Configuration and request context

`Configuration(prefix, source)` takes a snapshot of the supplied mapping or environment. Required values, bounded integers and strict boolean parsing raise ConfigurationError without printing the input. The observability module carries a version 00 trace parent through async tasks.

```python
from base_core import Configuration
from base_core.observability import structured_logger, trace

settings = Configuration("DEMO_", {"DEMO_WORKERS": "4"})
workers = settings.integer("WORKERS", minimum=1, maximum=16)
logger = structured_logger("catalog")
with trace("catalog.read") as request:
    with trace("database") as child:
        assert child.parent_id == request.span_id
        logger.info("catalog_loaded", extra={"fields": {"workers": workers}})
```

A trace reporter receives the finished span, duration in seconds and a success flag. Pass only known-safe event names and structured fields. The JSON formatter hides common credential field names recursively. Free text is not scrubbed. Exporting telemetry is the host's responsibility.
