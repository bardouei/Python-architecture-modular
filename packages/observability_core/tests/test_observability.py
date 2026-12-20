import asyncio

import pytest
from base_core.observability import current_span, trace
from observability_core import Monitor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


async def test_probes():
    monitor = Monitor()

    async def broken():
        raise ValueError("private")

    result = await monitor.health(
        {
            "slow": lambda: asyncio.sleep(1, True),
            "ready": lambda: asyncio.sleep(0, True),
            "broken": broken,
        },
        deadline=0.03,
    )
    assert result == {"slow": False, "ready": True, "broken": False}
    assert b'dependency_up{dependency="ready"} 1.0' in monitor.scrape()
    with pytest.raises(ValueError):
        await monitor.health({}, deadline=0)
    monitor.close()


def test_trace_bridge():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monitor = Monitor(provider)
    with trace("external") as parent, monitor.operation("api") as carrier:
        assert current_span().trace_id == parent.trace_id
        assert parent.trace_id in carrier["traceparent"]
    with pytest.raises(ValueError), monitor.operation("worker", parent=carrier["traceparent"]):
        raise ValueError("private")
    first, second = exporter.get_finished_spans()
    assert first.context.span_id == second.parent.span_id and not second.events
    assert b'operations_total{operation="worker",outcome="error"} 1.0' in monitor.scrape()
    with pytest.raises(ValueError), monitor.operation(""):
        pass
    monitor.close()
    provider.shutdown()
