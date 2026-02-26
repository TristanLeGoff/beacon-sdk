"""Tests for BeaconLogHandler."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from beacon_sdk.dsn import Dsn
from beacon_sdk.hub import Hub, HubConfig
from beacon_sdk.logging import BeaconLogHandler
from beacon_sdk.transport import Envelope

VALID_DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"


@pytest.fixture()
def hub() -> Hub:
    """Initialize a Hub with a mock transport."""
    h = Hub.init(dsn=Dsn.parse(VALID_DSN), config=HubConfig(service="test-svc"))
    h.transport = MagicMock()
    return h


@pytest.fixture()
def handler() -> BeaconLogHandler:
    """Create a handler with DEBUG level for testing (captures everything)."""
    return BeaconLogHandler(level=logging.DEBUG)


@pytest.fixture()
def logger(handler: BeaconLogHandler) -> logging.Logger:
    """Create a named test logger with the Beacon handler attached."""
    log = logging.getLogger("test.beacon.handler")
    log.addHandler(handler)
    log.setLevel(logging.DEBUG)
    yield log
    log.removeHandler(handler)


def test_emit_sends_log_envelope(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """A WARNING log record is captured and sent via transport."""
    logger.warning("Something happened")

    hub.transport.send.assert_called_once()
    envelope = hub.transport.send.call_args[0][0]
    assert isinstance(envelope, Envelope)
    assert envelope.payload["level"] == "warning"
    assert envelope.payload["message"] == "Something happened"


def test_noop_when_hub_not_initialized(handler: BeaconLogHandler):
    """When Hub.current() is None, emit() does nothing (no error, no call)."""
    # Hub is not initialized (no hub fixture used)
    Hub.reset()
    record = logging.LogRecord(
        name="test",
        level=logging.WARNING,
        pathname="",
        lineno=0,
        msg="test message",
        args=(),
        exc_info=None,
    )
    # Should not raise
    handler.emit(record)


def test_level_mapping(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Python log levels map to lowercase strings in the payload."""
    levels = [
        (logging.DEBUG, "debug"),
        (logging.INFO, "info"),
        (logging.WARNING, "warning"),
        (logging.ERROR, "error"),
        (logging.CRITICAL, "critical"),
    ]
    for py_level, expected_str in levels:
        hub.transport.send.reset_mock()
        logger.log(py_level, "test at %s", expected_str)
        envelope = hub.transport.send.call_args[0][0]
        assert envelope.payload["level"] == expected_str, (
            f"Expected {expected_str!r}, got {envelope.payload['level']!r}"
        )


def test_message_uses_formatter(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Custom Formatter on the handler is used for the message."""
    handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    logger.warning("formatted test")

    envelope = hub.transport.send.call_args[0][0]
    assert envelope.payload["message"] == "[WARNING] formatted test"


def test_timestamp_is_utc_milliseconds(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Verify timestamp is record.created converted to milliseconds."""
    logger.warning("test")
    envelope = hub.transport.send.call_args[0][0]
    payload = envelope.payload

    # The timestamp should be an integer (milliseconds)
    assert isinstance(payload["timestamp"], int)
    assert payload["timestamp"] > 0
    # Rough sanity check: timestamp should be in a reasonable range
    # (after year 2020, before year 2100)
    assert 1_577_836_800_000 < payload["timestamp"] < 4_102_444_800_000


def test_logger_name_from_record(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """The logger_name field matches record.name."""
    logger.warning("test")
    envelope = hub.transport.send.call_args[0][0]
    assert envelope.payload["logger_name"] == "test.beacon.handler"


def test_service_from_hub_config(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """The service field is 'test-svc' (from HubConfig)."""
    logger.warning("test")
    envelope = hub.transport.send.call_args[0][0]
    assert envelope.payload["service"] == "test-svc"


def test_envelope_url_is_logs_url(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """The Envelope.url is the logs ingestion URL."""
    logger.warning("test")
    envelope = hub.transport.send.call_args[0][0]
    assert envelope.url == "http://localhost:8005/ingest/logs"


def test_extra_attributes_captured(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Extra attributes passed via extra= are captured in the payload."""
    logger.warning("msg", extra={"request_id": "abc", "duration_ms": 42})
    envelope = hub.transport.send.call_args[0][0]
    extra = envelope.payload["extra"]
    assert extra["request_id"] == "abc"
    assert extra["duration_ms"] == 42


def test_extra_is_none_when_no_extras(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """A plain log call produces no extra key in the payload."""
    logger.warning("msg")
    envelope = hub.transport.send.call_args[0][0]
    # to_dict() filters out None values, so 'extra' key should be absent
    assert "extra" not in envelope.payload


def test_anti_recursion_guard(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Verify that recursive log records from transport are blocked."""
    call_count = 0

    def fake_send(envelope):
        nonlocal call_count
        call_count += 1
        # Simulate httpx emitting a log record during send
        logger.warning("httpx internal: sending request")

    hub.transport.send = fake_send

    logger.warning("Original log message")

    # Only the original message triggers send, not the recursive one
    assert call_count == 1


def test_minimum_level_default_is_warning(hub: Hub):
    """Default handler skips INFO but captures WARNING."""
    default_handler = BeaconLogHandler()
    log = logging.getLogger("test.beacon.default_level")
    log.addHandler(default_handler)
    log.setLevel(logging.DEBUG)

    try:
        log.info("should be skipped")
        hub.transport.send.assert_not_called()

        log.warning("should be captured")
        hub.transport.send.assert_called_once()
    finally:
        log.removeHandler(default_handler)


def test_minimum_level_configurable(hub: Hub):
    """Handler with level=ERROR skips WARNING but captures ERROR."""
    error_handler = BeaconLogHandler(level=logging.ERROR)
    log = logging.getLogger("test.beacon.configurable_level")
    log.addHandler(error_handler)
    log.setLevel(logging.DEBUG)

    try:
        log.warning("should be skipped")
        hub.transport.send.assert_not_called()

        log.error("should be captured")
        hub.transport.send.assert_called_once()
    finally:
        log.removeHandler(error_handler)


def test_emit_exception_does_not_propagate(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Exceptions in transport.send() are caught, not propagated."""
    hub.transport.send.side_effect = RuntimeError("transport failure")

    # Should not raise
    logger.warning("this should not crash")


def test_payload_matches_ingest_schema(
    hub: Hub, handler: BeaconLogHandler, logger: logging.Logger
):
    """Verify payload keys match IngestLogRequest schema exactly."""
    logger.warning("test message", extra={"custom_key": "value"})
    envelope = hub.transport.send.call_args[0][0]
    payload = envelope.payload

    allowed_keys = {
        "level", "message", "service", "logger_name", "extra", "timestamp",
        "trace_id", "user_id", "user_data",
        "caller_file", "caller_function", "caller_line",
        "http_method", "http_route",
    }
    assert set(payload.keys()).issubset(allowed_keys)

    # Required keys must be present
    assert "level" in payload
    assert "message" in payload
    assert "timestamp" in payload
