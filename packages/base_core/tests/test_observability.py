import asyncio
import io
import json

import pytest
from base_core import Configuration, ConfigurationError
from base_core.observability import current_span, structured_logger, trace


def test_settings_are_snapshot():
    env = {"APP_SIZE": "8", "APP_ENABLE": "YeS", "APP_BAD": "secret"}
    config = Configuration("APP_", env)
    env.clear()
    assert config.integer("SIZE", minimum=1, maximum=10) == 8
    assert config.boolean("ENABLE")
    assert config.integer("MISSING", default=7) == 7
    assert not config.boolean("MISSING", default=False)
    for check in [
        lambda: config.integer("SIZE", maximum=5),
        lambda: config.boolean("BAD"),
        lambda: config.integer("BAD"),
        lambda: config.get("MISSING"),
    ]:
        with pytest.raises(ConfigurationError) as error:
            check()
        assert "secret" not in str(error.value)


async def test_nested_trace_and_log_redaction():
    dest = io.StringIO()
    logger = structured_logger("svc", stream=dest)
    reports = []

    async def work():
        with trace("task", report=lambda *args: reports.append(args)) as child:
            logger.info(
                "read",
                extra={
                    "fields": {
                        "rows": 2,
                        "meta": [
                            {
                                "Authorization": "sensitive",
                                "password": "sensitive",
                                "api_key": "sensitive",
                            }
                        ],
                    }
                },
            )
            await asyncio.sleep(0)
            return child

    with trace("parent", parent="invalid") as outer:
        left, right = await asyncio.gather(work(), work())
        assert current_span() == outer
        assert left.trace_id == right.trace_id == outer.trace_id and left.span_id != right.span_id
        assert left.parent_id == outer.span_id
        assert "sensitive" not in dest.getvalue()
        assert json.loads(dest.getvalue().splitlines()[0])["trace_id"] == outer.trace_id
    with trace("downstream", parent=left.traceparent) as child:
        assert child.parent_id == left.span_id
    assert all(report[2] for report in reports)
    with pytest.raises(ValueError), trace("failed", report=lambda *args: reports.append(args)):
        raise ValueError()
    assert reports[-1][2] is False and current_span() is None


def test_unavailable_reporter_and_unknown_data(caplog):
    def broken(*args):
        raise RuntimeError("unavailable")

    dest = io.StringIO()
    with trace("demo", report=broken):
        structured_logger("example", stream=dest).info(
            "record", extra={"fields": {"obj": object(), "number": float("inf")}}
        )
    assert "Span reporter failed" in caplog.text
    assert json.loads(dest.getvalue())["fields"] == {"obj": "[unsupported]", "number": None}
