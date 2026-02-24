"""Tests for the public API in beacon_sdk.__init__."""

from __future__ import annotations

import logging

import pytest

import beacon_sdk
from beacon_sdk.dsn import InvalidDsnError
from beacon_sdk.hub import Hub
from beacon_sdk.logging import BeaconLogHandler
from beacon_sdk.transport import Envelope

VALID_DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"


@pytest.fixture(autouse=True)
def cleanup_sdk():
    """Reset SDK state after each test."""
    yield
    # Remove any log handler that was attached
    if beacon_sdk._log_handler is not None:
        logging.getLogger().removeHandler(beacon_sdk._log_handler)
        beacon_sdk._log_handler = None
    Hub.reset()


class FakeTransport:
    """A fake transport that records sent envelopes."""

    def __init__(self):
        self.envelopes: list[Envelope] = []
        self.closed = False

    def send(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)

    async def shutdown(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# Tests 1-8: init()
# ---------------------------------------------------------------------------


def test_init_creates_hub():
    """After init(dsn=VALID_DSN, service='svc'), Hub.current() is not None."""
    beacon_sdk.init(dsn=VALID_DSN, service="svc")
    hub = Hub.current()
    assert hub is not None
    assert hub.config.service == "svc"


def test_init_attaches_log_handler():
    """After init(dsn=VALID_DSN), the root logger has a BeaconLogHandler."""
    beacon_sdk.init(dsn=VALID_DSN)
    root = logging.getLogger()
    assert any(isinstance(h, BeaconLogHandler) for h in root.handlers)


def test_init_dry_run_none_dsn():
    """init(dsn=None) creates no Hub."""
    beacon_sdk.init(dsn=None)
    assert Hub.current() is None


def test_init_dry_run_empty_dsn():
    """init(dsn='') creates no Hub."""
    beacon_sdk.init(dsn="")
    assert Hub.current() is None


def test_init_invalid_dsn_raises():
    """init(dsn='ftp://bad') raises InvalidDsnError."""
    with pytest.raises(InvalidDsnError):
        beacon_sdk.init(dsn="ftp://bad")


def test_init_custom_transport_options():
    """init() propagates transport options to HubConfig."""
    beacon_sdk.init(
        dsn=VALID_DSN,
        max_queue_size=500,
        batch_size=10,
        flush_interval=1.0,
    )
    hub = Hub.current()
    assert hub is not None
    assert hub.config.max_queue_size == 500
    assert hub.config.batch_size == 10
    assert hub.config.flush_interval == 1.0


def test_init_custom_log_level():
    """init(log_level=logging.ERROR) attaches a handler with level ERROR."""
    beacon_sdk.init(dsn=VALID_DSN, log_level=logging.ERROR)
    assert beacon_sdk._log_handler is not None
    assert beacon_sdk._log_handler.level == logging.ERROR


def test_init_reinit_replaces_hub():
    """Calling init() twice replaces the hub (second DSN/service wins)."""
    beacon_sdk.init(dsn=VALID_DSN, service="first")
    beacon_sdk.init(dsn=VALID_DSN, service="second")
    hub = Hub.current()
    assert hub is not None
    assert hub.config.service == "second"
    # Should not accumulate log handlers
    root = logging.getLogger()
    beacon_handlers = [h for h in root.handlers if isinstance(h, BeaconLogHandler)]
    assert len(beacon_handlers) == 1


# ---------------------------------------------------------------------------
# Tests 9-16: capture_exception()
# ---------------------------------------------------------------------------


def test_capture_exception_with_explicit_exc():
    """capture_exception(exc) sends an error envelope with correct type/value."""
    beacon_sdk.init(dsn=VALID_DSN, service="test-svc")
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    exc = ValueError("boom")
    try:
        raise exc
    except ValueError:
        beacon_sdk.capture_exception(exc)

    assert len(fake.envelopes) == 1
    envelope = fake.envelopes[0]
    assert envelope.url == "http://localhost:8005/ingest/errors"
    assert envelope.payload["exception_type"] == "ValueError"
    assert envelope.payload["exception_value"] == "boom"
    assert envelope.payload["service"] == "test-svc"


def test_capture_exception_from_exc_info():
    """capture_exception() (no arg) uses sys.exc_info()."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    try:
        raise RuntimeError("oops")
    except RuntimeError:
        beacon_sdk.capture_exception()  # no argument — uses sys.exc_info()

    assert len(fake.envelopes) == 1
    assert fake.envelopes[0].payload["exception_type"] == "RuntimeError"
    assert fake.envelopes[0].payload["exception_value"] == "oops"


def test_capture_exception_no_active_exc_is_noop():
    """capture_exception() outside any except block does nothing."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    beacon_sdk.capture_exception()  # no active exception

    assert len(fake.envelopes) == 0


def test_capture_exception_noop_when_not_initialized():
    """capture_exception() without init() does not raise."""
    # Should not raise any exception
    beacon_sdk.capture_exception(ValueError("x"))


def test_capture_exception_includes_service():
    """After init(service='my-svc'), the payload contains service."""
    beacon_sdk.init(dsn=VALID_DSN, service="my-svc")
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    exc = ValueError("test")
    try:
        raise exc
    except ValueError:
        beacon_sdk.capture_exception(exc)

    assert fake.envelopes[0].payload["service"] == "my-svc"


def test_capture_exception_includes_environment():
    """The payload contains environment with python_version, os, hostname."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    exc = ValueError("test")
    try:
        raise exc
    except ValueError:
        beacon_sdk.capture_exception(exc)

    env = fake.envelopes[0].payload["environment"]
    assert "python_version" in env
    assert "os" in env
    assert "hostname" in env


def test_capture_exception_includes_timestamp():
    """The payload contains a timestamp that is an integer > 0."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    exc = ValueError("test")
    try:
        raise exc
    except ValueError:
        beacon_sdk.capture_exception(exc)

    ts = fake.envelopes[0].payload["timestamp"]
    assert isinstance(ts, int)
    assert ts > 0


def test_capture_exception_request_data_is_none():
    """For manual captures, request_data should not be in the payload dict."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    exc = ValueError("test")
    try:
        raise exc
    except ValueError:
        beacon_sdk.capture_exception(exc)

    assert "request_data" not in fake.envelopes[0].payload


# ---------------------------------------------------------------------------
# Tests 17-21: capture_message()
# ---------------------------------------------------------------------------


def test_capture_message_sends_log():
    """capture_message sends a log envelope with correct message and level."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    beacon_sdk.capture_message("hello", level="warning")

    assert len(fake.envelopes) == 1
    envelope = fake.envelopes[0]
    assert envelope.url == "http://localhost:8005/ingest/logs"
    assert envelope.payload["message"] == "hello"
    assert envelope.payload["level"] == "warning"


def test_capture_message_default_level():
    """capture_message('hi') sends with level='info'."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    beacon_sdk.capture_message("hi")

    assert fake.envelopes[0].payload["level"] == "info"


def test_capture_message_includes_service():
    """After init(service='svc'), the payload contains service."""
    beacon_sdk.init(dsn=VALID_DSN, service="svc")
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    beacon_sdk.capture_message("test")

    assert fake.envelopes[0].payload["service"] == "svc"


def test_capture_message_includes_timestamp():
    """The payload contains a timestamp that is an integer > 0."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    beacon_sdk.capture_message("test")

    ts = fake.envelopes[0].payload["timestamp"]
    assert isinstance(ts, int)
    assert ts > 0


def test_capture_message_noop_when_not_initialized():
    """capture_message() without init() does not raise."""
    # Should not raise any exception
    beacon_sdk.capture_message("x")


# ---------------------------------------------------------------------------
# Tests 22-24: shutdown()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shutdown_removes_log_handler():
    """After init() and await shutdown(), the root logger has no BeaconLogHandler."""
    beacon_sdk.init(dsn=VALID_DSN)
    root = logging.getLogger()
    assert any(isinstance(h, BeaconLogHandler) for h in root.handlers)

    # Replace transport with fake to avoid async issues
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    await beacon_sdk.shutdown()

    assert not any(isinstance(h, BeaconLogHandler) for h in root.handlers)
    assert beacon_sdk._log_handler is None


@pytest.mark.asyncio
async def test_shutdown_calls_hub_shutdown():
    """After init(), await shutdown() shuts down the transport."""
    beacon_sdk.init(dsn=VALID_DSN)
    hub = Hub.current()
    fake = FakeTransport()
    hub.transport = fake

    await beacon_sdk.shutdown()

    assert fake.closed is True


@pytest.mark.asyncio
async def test_shutdown_safe_when_not_initialized():
    """await shutdown() without init() does not raise."""
    await beacon_sdk.shutdown()


# ---------------------------------------------------------------------------
# Tests 25-26: get_middleware()
# ---------------------------------------------------------------------------


def test_get_middleware_returns_class():
    """get_middleware() returns the BeaconMiddleware class."""
    from beacon_sdk.middleware import BeaconMiddleware

    result = beacon_sdk.get_middleware()
    assert result is BeaconMiddleware


def test_get_middleware_before_init():
    """get_middleware() works even before init() is called."""
    result = beacon_sdk.get_middleware()
    # It should return a class, not None
    assert result is not None
    assert isinstance(result, type)
