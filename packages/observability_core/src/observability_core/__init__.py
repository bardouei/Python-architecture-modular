"""Isolated Prometheus registries, distributed spans and bounded health probes."""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager

from base_core.observability import current_span, trace
from opentelemetry import trace as otel
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class Monitor:
    """Supply static operation names. The caller owns any injected tracer provider."""

    def __init__(self, provider: TracerProvider | None = None):
        self._provider = provider or TracerProvider()
        self._owns = provider is None
        self._tracer = self._provider.get_tracer("modular.observability")
        self.registry = CollectorRegistry()
        self._calls = Counter(
            "operations", "Completed operations", ["operation", "outcome"], registry=self.registry
        )
        self._duration = Histogram(
            "operation_seconds", "Elapsed time", ["operation"], registry=self.registry
        )
        self._active = Gauge(
            "in_progress", "Active operations", ["operation"], registry=self.registry
        )
        self._health = Gauge(
            "dependency_up", "Dependency health", ["dependency"], registry=self.registry
        )

    def close(self) -> None:
        if self._owns:
            self._provider.shutdown()

    @contextmanager
    def operation(self, name: str, *, parent: str | None = None) -> Iterator[dict[str, str]]:
        if not name.strip():
            raise ValueError("Missing operation name")
        active = current_span()
        if parent is None and active and not otel.get_current_span().get_span_context().is_valid:
            parent = active.traceparent
        propagation = TraceContextTextMapPropagator()
        context = propagation.extract({"traceparent": parent}) if parent else None
        start = time.perf_counter()
        outcome = "error"
        self._active.labels(name).inc()
        try:
            with self._tracer.start_as_current_span(
                name, context=context, record_exception=False, set_status_on_exception=False
            ) as span:
                headers: dict[str, str] = {}
                propagation.inject(headers)
                try:
                    with trace(name, parent=headers.get("traceparent")):
                        yield headers
                except BaseException:
                    span.set_status(otel.StatusCode.ERROR)
                    raise
                outcome = "success"
        finally:
            self._calls.labels(name, outcome).inc()
            self._duration.labels(name).observe(time.perf_counter() - start)
            self._active.labels(name).dec()

    def scrape(self) -> bytes:
        return generate_latest(self.registry)

    async def health(
        self, checks: Mapping[str, Callable[[], Awaitable[bool]]], *, deadline: float = 2
    ) -> dict[str, bool]:
        if not math.isfinite(deadline) or deadline <= 0:
            raise ValueError("Expected a positive deadline")

        async def run(name: str, probe: Callable[[], Awaitable[bool]]) -> tuple[str, bool]:
            try:
                async with asyncio.timeout(deadline):
                    ok = await probe() is True
            except Exception:
                ok = False
            self._health.labels(name).set(int(ok))
            return name, ok

        return dict(await asyncio.gather(*(run(name, probe) for name, probe in checks.items())))
