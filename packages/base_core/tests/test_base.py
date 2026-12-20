import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from base_core import (
    AppEnvironment,
    ConfigurationError,
    LockIsolated,
    Logger,
    now_timestamp,
    safe_get,
)


def test_settings(monkeypatch):
    monkeypatch.setenv("APP_ENV", " Production ")
    assert not AppEnvironment.from_env().enables_verbose_logging
    monkeypatch.setenv("APP_ENV", "not-valid")
    with pytest.raises(ConfigurationError):
        AppEnvironment.from_env()
    monkeypatch.delenv("APP_ENV")
    assert AppEnvironment.from_env().enables_verbose_logging
    assert now_timestamp() > 0
    assert [safe_get(["ok"], i) for i in [-1, 0, 1]] == [None, "ok", None]


def test_atomic_counter_and_snapshot():
    counter = LockIsolated(0)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: counter.update(lambda n: n + 1), range(1000)))
    assert counter.snapshot() == 1000
    values = LockIsolated([0])
    values.update(lambda x: x + [1]).append(2)
    values.snapshot().clear()
    assert values.snapshot() == [0, 1]


def test_message_filter_and_metadata(caplog):
    records = []
    logger = Logger("app", "auth", destination=records.append)
    logger.log(logging.DEBUG, lambda: pytest.fail("not lazy"))
    logger.log(logging.INFO, lambda: "ready")
    assert len(records) == 1 and records[0].msg == "ready" and records[0].pathname == __file__
    with caplog.at_level(logging.INFO):
        Logger("app", "worker").log(logging.INFO, "hello")
    assert caplog.records[-1].name == "app.worker"
