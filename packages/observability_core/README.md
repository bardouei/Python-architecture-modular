# ObservabilityCore

Instrument operations with OpenTelemetry, bridge BaseCore trace IDs and export isolated Prometheus metrics.

```python
import asyncio
from observability_core import Monitor

monitor = Monitor()
with monitor.operation("read") as headers:
    assert "traceparent" in headers
assert asyncio.run(monitor.health({"cache": lambda: asyncio.sleep(0, True)}))["cache"]
assert b"operations_total" in monitor.scrape()
monitor.close()
```

Pass a configured OpenTelemetry SDK tracer provider to export spans. An injected provider remains application-owned. Accept incoming trace context only from trusted sources. Expose `scrape()` on a restricted monitoring endpoint. Use stable operation and probe names. Never put user IDs, secrets or unbounded paths in labels.
