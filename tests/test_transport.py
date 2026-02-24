"""Tests for the AsyncTransport."""

import asyncio

import httpx
import pytest

from beacon_sdk.dsn import Dsn
from beacon_sdk.transport import AsyncTransport, Envelope

DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=testkey123"


def make_transport(**kwargs) -> AsyncTransport:
    """Create a transport with default DSN for testing."""
    return AsyncTransport(dsn=Dsn.parse(DSN), **kwargs)


def make_log_envelope() -> Envelope:
    """Create a sample log envelope."""
    return Envelope(
        url="http://localhost:8005/ingest/logs",
        payload={"level": "info", "message": "test", "timestamp": 1000},
    )


def make_error_envelope() -> Envelope:
    """Create a sample error envelope."""
    return Envelope(
        url="http://localhost:8005/ingest/errors",
        payload={
            "exception_type": "ValueError",
            "exception_value": "bad",
            "traceback": [],
            "timestamp": 1000,
        },
    )


class TestSend:
    """Tests for AsyncTransport.send()."""

    def test_send_enqueues_event(self):
        """send() adds an envelope to the internal queue."""
        transport = make_transport()
        transport.send(make_log_envelope())
        assert transport._queue.qsize() == 1

    def test_send_drops_when_full(self):
        """When the queue is full, events are dropped with a warning."""
        transport = make_transport(max_queue_size=1)
        transport.send(make_log_envelope())
        assert transport._queue.qsize() == 1

        with pytest.warns(UserWarning, match="event buffer full"):
            transport.send(make_log_envelope())

        # Second event was dropped; queue still has 1 item.
        assert transport._queue.qsize() == 1

    async def test_send_after_shutdown_is_noop(self):
        """send() after shutdown() does not enqueue anything."""
        transport = make_transport()
        await transport.shutdown()
        transport.send(make_log_envelope())
        assert transport._queue.qsize() == 0

    def test_flush_loop_starts_lazily(self):
        """The background flush task is None before send() and created after."""
        transport = make_transport()
        assert transport._flush_task is None

        # send() in a running event loop should create the task.
        # We can't guarantee a running loop here (sync test), so just verify
        # the task remains None when no loop is available.
        transport.send(make_log_envelope())
        # In sync context the task won't be created (no running loop), but
        # the event is still enqueued.
        assert transport._queue.qsize() == 1

    async def test_flush_loop_starts_lazily_async(self):
        """In an async context, send() lazily starts the flush task."""
        transport = make_transport(flush_interval=100.0)
        assert transport._flush_task is None

        transport.send(make_log_envelope())

        # Give the event loop a chance to run the _ensure_running task.
        await asyncio.sleep(0)

        assert transport._flush_task is not None
        assert not transport._flush_task.done()

        # Cleanup: cancel the flush task so the test doesn't hang.
        transport._flush_task.cancel()
        await asyncio.gather(transport._flush_task, return_exceptions=True)


class TestFlush:
    """Tests for the internal _flush() method."""

    async def test_flush_sends_to_correct_url(self):
        """_flush() sends POSTs to the correct URLs for logs and errors."""
        transport = make_transport()

        captured_requests: list[httpx.Request] = []

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(202, json={"status": "queued"})

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )

        transport.send(make_log_envelope())
        transport.send(make_error_envelope())
        await transport._flush()

        urls = {str(r.url) for r in captured_requests}
        assert "http://localhost:8005/ingest/logs" in urls
        assert "http://localhost:8005/ingest/errors" in urls
        assert len(captured_requests) == 2

    async def test_flush_sends_auth_header(self):
        """_flush() includes the X-Beacon-Key authentication header."""
        transport = make_transport()

        captured_requests: list[httpx.Request] = []

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(202, json={"status": "queued"})

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )

        transport.send(make_log_envelope())
        await transport._flush()

        assert len(captured_requests) == 1
        assert captured_requests[0].headers["X-Beacon-Key"] == "testkey123"

    async def test_flush_clears_queue(self):
        """After _flush(), the queue is empty."""
        transport = make_transport()

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(202, json={"status": "queued"})

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )

        for _ in range(3):
            transport.send(make_log_envelope())

        assert transport._queue.qsize() == 3
        await transport._flush()
        assert transport._queue.qsize() == 0


class TestFailureHandling:
    """Tests for error handling during send."""

    async def test_send_failure_drops_silently(self):
        """HTTP failures are swallowed, and a single warning is emitted."""
        transport = make_transport()

        async def failing_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(failing_handler),
        )

        transport.send(make_log_envelope())
        transport.send(make_log_envelope())

        with pytest.warns(UserWarning, match="failed to send event"):
            await transport._flush()

        # Queue should be drained even though sending failed.
        assert transport._queue.qsize() == 0


class TestShutdown:
    """Tests for the shutdown() method."""

    async def test_shutdown_flushes_remaining(self):
        """shutdown() flushes all remaining events before closing."""
        transport = make_transport()

        captured_requests: list[httpx.Request] = []

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(202, json={"status": "queued"})

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )

        for _ in range(5):
            transport.send(make_log_envelope())

        # Start the flush loop so shutdown has something to cancel.
        await transport._ensure_running()

        await transport.shutdown()

        assert len(captured_requests) == 5
        assert transport._queue.qsize() == 0

    async def test_shutdown_closes_client(self):
        """shutdown() closes the httpx client."""
        transport = make_transport()

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(202, json={"status": "queued"})

        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )
        await transport._ensure_running()

        assert not transport._client.is_closed
        await transport.shutdown()
        assert transport._client.is_closed


class TestHubTransport:
    """Tests for Hub integration with transport."""

    def test_hub_init_creates_transport(self):
        """Hub.init() creates an AsyncTransport on the hub instance."""
        from beacon_sdk.hub import Hub, HubConfig

        dsn = Dsn.parse(DSN)
        hub = Hub.init(dsn=dsn, config=HubConfig())
        assert hub.transport is not None
        assert isinstance(hub.transport, AsyncTransport)

    def test_hub_config_defaults(self):
        """HubConfig has correct defaults for transport fields."""
        from beacon_sdk.hub import HubConfig

        config = HubConfig()
        assert config.max_queue_size == 1000
        assert config.batch_size == 50
        assert config.flush_interval == 5.0

    async def test_hub_shutdown(self):
        """Hub.shutdown() calls transport.shutdown()."""
        from beacon_sdk.hub import Hub, HubConfig

        dsn = Dsn.parse(DSN)
        hub = Hub.init(dsn=dsn, config=HubConfig())

        # Inject a mock client so shutdown doesn't fail on None.
        async def mock_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(202, json={"status": "queued"})

        hub.transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(mock_handler),
        )

        await Hub.shutdown()

        assert hub.transport._closed is True
