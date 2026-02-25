"""Tests for BeaconMiddleware and serializer functions."""

from __future__ import annotations

import platform
import socket
import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

import beacon_sdk

from beacon_sdk.dsn import Dsn
from beacon_sdk.hub import Hub, HubConfig
from beacon_sdk.middleware import BeaconMiddleware
from beacon_sdk.serializer import (
    _MAX_BODY_SIZE,
    _read_source_context,
    make_timestamp,
    serialize_environment,
    serialize_exception,
    serialize_request,
)
from beacon_sdk.transport import Envelope
from beacon_sdk.types import EnvironmentData, RequestData, StackFrame

DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=testkey123"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def build_request(
    method: str = "GET",
    path: str = "/test",
    headers: dict | None = None,
    query_string: str = "",
    body: bytes = b"",
) -> Request:
    """Build a Starlette Request for testing."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query_string.encode(),
        "headers": [
            (k.lower().encode(), v.encode()) for k, v in (headers or {}).items()
        ],
    }

    async def receive():
        return {"type": "http.request", "body": body}

    return Request(scope, receive)


def create_test_app() -> FastAPI:
    """Create a minimal FastAPI app with BeaconMiddleware for testing."""
    app = FastAPI()
    app.add_middleware(BeaconMiddleware)

    @app.get("/ok")
    async def ok():
        return {"status": "ok"}

    @app.get("/fail")
    async def fail():
        raise ValueError("something broke")

    @app.post("/echo")
    async def echo(request: Request):
        body = await request.body()
        return {"body": body.decode()}

    @app.get("/not-found")
    async def not_found():
        raise HTTPException(status_code=404, detail="Not found")

    @app.get("/bad-request")
    async def bad_request():
        raise HTTPException(status_code=400, detail="Bad request")

    @app.get("/unauthorized")
    async def unauthorized():
        raise HTTPException(status_code=401, detail="Unauthorized")

    @app.get("/forbidden")
    async def forbidden():
        raise HTTPException(status_code=403, detail="Forbidden")

    @app.get("/gone")
    async def gone():
        raise HTTPException(status_code=410, detail="Gone")

    @app.get("/manual-capture")
    async def manual_capture():
        try:
            raise LookupError("item not found")
        except LookupError as e:
            beacon_sdk.capture_exception(e)
        raise HTTPException(status_code=404, detail="Not found")

    return app


@pytest.fixture()
def mock_transport():
    """Create a Hub with a mock transport and return the mock."""
    hub = Hub.init(dsn=Dsn.parse(DSN), config=HubConfig(service="test-svc"))
    mock = MagicMock()
    mock.send = MagicMock()
    hub.transport = mock
    return mock


@pytest.fixture()
def mock_transport_with_http_errors():
    """Create a Hub with capture_http_errors=True and a mock transport."""
    hub = Hub.init(
        dsn=Dsn.parse(DSN),
        config=HubConfig(
            service="test-svc",
            capture_http_errors=True,
            http_error_exclude=frozenset({401, 403}),
        ),
    )
    mock = MagicMock()
    mock.send = MagicMock()
    hub.transport = mock
    return mock


# ---------------------------------------------------------------------------
# serialize_exception() tests
# ---------------------------------------------------------------------------


class TestSerializeException:
    def test_basic(self):
        try:
            raise ValueError("bad input")
        except Exception as e:
            exc_type, exc_value, frames = serialize_exception(e)

        assert exc_type == "ValueError"
        assert exc_value == "bad input"
        assert len(frames) >= 1
        assert frames[-1].function == "test_basic"

    def test_type_name(self):
        try:
            raise KeyError("x")
        except Exception as e:
            exc_type, _, _ = serialize_exception(e)

        assert exc_type == "KeyError"

    def test_long_value_truncated(self):
        try:
            raise ValueError("x" * 3000)
        except Exception as e:
            _, exc_value, _ = serialize_exception(e)

        assert len(exc_value) == 2048

    def test_no_traceback(self):
        exc = ValueError("no tb")
        exc_type, exc_value, frames = serialize_exception(exc)

        assert frames == []
        assert exc_type == "ValueError"
        assert exc_value == "no tb"

    def test_nested_traceback(self):
        def level_3():
            raise RuntimeError("deep")

        def level_2():
            level_3()

        def level_1():
            level_2()

        try:
            level_1()
        except Exception as e:
            _, _, frames = serialize_exception(e)

        function_names = [f.function for f in frames]
        assert "level_1" in function_names
        assert "level_2" in function_names
        assert "level_3" in function_names
        assert len(frames) >= 3

    def test_frame_fields(self):
        try:
            raise TypeError("check fields")
        except Exception as e:
            _, _, frames = serialize_exception(e)

        for frame in frames:
            assert isinstance(frame, StackFrame)
            assert isinstance(frame.file, str)
            assert isinstance(frame.line, int)
            assert frame.line > 0
            assert isinstance(frame.function, str)
            assert frame.locals is None or isinstance(frame.locals, dict)

    def test_source_context_populated(self):
        try:
            raise ValueError("context test")
        except Exception as e:
            _, _, frames = serialize_exception(e)

        last_frame = frames[-1]
        assert last_frame.in_app is True
        assert last_frame.context_line is not None
        assert "raise ValueError" in last_frame.context_line
        assert last_frame.pre_context is not None
        assert last_frame.post_context is not None

    def test_source_context_line_numbers(self):
        try:
            raise ValueError("line count test")
        except Exception as e:
            _, _, frames = serialize_exception(e)

        last_frame = frames[-1]
        if last_frame.pre_context is not None:
            assert len(last_frame.pre_context) <= 5
        if last_frame.post_context is not None:
            assert len(last_frame.post_context) <= 5

    def test_source_context_none_for_non_app_frames(self):
        try:
            raise ValueError("non-app test")
        except Exception as e:
            _, _, frames = serialize_exception(e)

        for frame in frames:
            if not frame.in_app:
                assert frame.context_line is None
                assert frame.pre_context is None
                assert frame.post_context is None

    def test_source_context_missing_file(self):
        fake_path = "/nonexistent/fake_file.py"
        code = compile("raise RuntimeError('fake')", fake_path, "exec")
        try:
            exec(code)
        except RuntimeError as e:
            _, _, frames = serialize_exception(e)

        last_frame = frames[-1]
        assert last_frame.context_line is None

    def test_read_source_context_helper(self):
        context_line, pre_context, post_context = _read_source_context(__file__, 1)
        assert context_line is not None
        assert '"""Tests for BeaconMiddleware' in context_line


# ---------------------------------------------------------------------------
# serialize_request() tests
# ---------------------------------------------------------------------------


class TestSerializeRequest:
    async def test_basic(self):
        request = await build_request(
            method="GET",
            path="/test",
            headers={"Content-Type": "application/json"},
            query_string="page=1",
        )
        result = await serialize_request(request)

        assert isinstance(result, RequestData)
        assert result.method == "GET"
        assert "/test" in result.url
        assert result.query_string == "page=1"
        assert result.headers["content-type"] == "application/json"

    async def test_sanitizes_authorization(self):
        request = await build_request(
            headers={"Authorization": "Bearer secret123"},
        )
        result = await serialize_request(request)

        assert result.headers["authorization"] == "[Filtered]"

    async def test_sanitizes_cookie(self):
        request = await build_request(
            headers={"Cookie": "session=abc"},
        )
        result = await serialize_request(request)

        assert result.headers["cookie"] == "[Filtered]"

    async def test_sanitizes_x_api_key(self):
        request = await build_request(
            headers={"X-Api-Key": "secret"},
        )
        result = await serialize_request(request)

        assert result.headers["x-api-key"] == "[Filtered]"

    async def test_sanitizes_x_beacon_key(self):
        request = await build_request(
            headers={"X-Beacon-Key": "mykey"},
        )
        result = await serialize_request(request)

        assert result.headers["x-beacon-key"] == "[Filtered]"

    async def test_preserves_safe_headers(self):
        request = await build_request(
            headers={"Accept": "text/html", "User-Agent": "test"},
        )
        result = await serialize_request(request)

        assert result.headers["accept"] == "text/html"
        assert result.headers["user-agent"] == "test"

    async def test_body_captured(self):
        request = await build_request(
            method="POST",
            body=b'{"name": "test"}',
        )
        result = await serialize_request(request)

        assert result.body == '{"name": "test"}'

    async def test_body_skipped_when_too_large(self):
        request = await build_request(
            method="POST",
            body=b"x" * (_MAX_BODY_SIZE + 1),
        )
        result = await serialize_request(request)

        assert result.body is None

    async def test_body_exactly_at_limit(self):
        request = await build_request(
            method="POST",
            body=b"x" * _MAX_BODY_SIZE,
        )
        result = await serialize_request(request)

        assert result.body == "x" * _MAX_BODY_SIZE

    async def test_empty_query_string(self):
        request = await build_request(method="GET")
        result = await serialize_request(request)

        assert result.query_string is None

    async def test_post_method(self):
        request = await build_request(method="POST", path="/api/data")
        result = await serialize_request(request)

        assert result.method == "POST"


# ---------------------------------------------------------------------------
# serialize_environment() tests
# ---------------------------------------------------------------------------


class TestSerializeEnvironment:
    def test_returns_environment_data(self):
        result = serialize_environment()
        assert isinstance(result, EnvironmentData)

    def test_python_version(self):
        result = serialize_environment()
        assert result.python_version == platform.python_version()

    def test_os(self):
        result = serialize_environment()
        assert result.os == platform.system()

    def test_hostname(self):
        result = serialize_environment()
        assert result.hostname == socket.gethostname()


# ---------------------------------------------------------------------------
# make_timestamp() tests
# ---------------------------------------------------------------------------


class TestMakeTimestamp:
    def test_is_int(self):
        result = make_timestamp()
        assert isinstance(result, int)

    def test_is_milliseconds(self):
        result = make_timestamp()
        assert result > 1_000_000_000_000

    def test_is_recent(self):
        result = make_timestamp()
        now_ms = time.time() * 1000
        assert abs(result - now_ms) < 1000


# ---------------------------------------------------------------------------
# BeaconMiddleware integration tests
# ---------------------------------------------------------------------------


class TestBeaconMiddleware:
    def test_passthrough_when_hub_not_initialized(self):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/ok")

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_passthrough_on_success(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/ok")

        assert response.status_code == 200
        mock_transport.send.assert_not_called()

    def test_captures_exception(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        mock_transport.send.assert_called_once()
        envelope = mock_transport.send.call_args[0][0]
        assert isinstance(envelope, Envelope)
        assert envelope.url == "http://localhost:8005/ingest/errors"

    def test_exception_still_propagates(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/fail")

        assert response.status_code == 500

    def test_payload_structure(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock_transport.send.call_args[0][0]
        payload = envelope.payload

        assert payload["exception_type"] == "ValueError"
        assert payload["exception_value"] == "something broke"
        assert payload["level"] == "error"
        assert "traceback" in payload
        assert "request_data" in payload
        assert "environment" in payload
        assert "timestamp" in payload

    def test_payload_has_request_data(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail?q=1")

        envelope = mock_transport.send.call_args[0][0]
        request_data = envelope.payload["request_data"]

        assert request_data["method"] == "GET"
        assert request_data["query_string"] == "q=1"
        assert "/fail" in request_data["url"]

    def test_payload_has_environment(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock_transport.send.call_args[0][0]
        env = envelope.payload["environment"]

        assert "python_version" in env
        assert "os" in env
        assert "hostname" in env
        assert isinstance(env["python_version"], str) and env["python_version"]
        assert isinstance(env["os"], str) and env["os"]
        assert isinstance(env["hostname"], str) and env["hostname"]

    def test_payload_has_traceback(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock_transport.send.call_args[0][0]
        tb = envelope.payload["traceback"]

        assert isinstance(tb, list)
        assert len(tb) >= 1
        for frame in tb:
            assert "file" in frame
            assert "line" in frame
            assert "function" in frame

    def test_payload_has_service(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock_transport.send.call_args[0][0]
        assert envelope.payload["service"] == "test-svc"

    def test_payload_service_none_when_not_configured(self):
        hub = Hub.init(dsn=Dsn.parse(DSN), config=HubConfig())
        mock = MagicMock()
        mock.send = MagicMock()
        hub.transport = mock

        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock.send.call_args[0][0]
        # to_dict() filters out None values, so "service" should be absent
        assert "service" not in envelope.payload

    def test_payload_timestamp_is_milliseconds(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/fail")

        envelope = mock_transport.send.call_args[0][0]
        assert isinstance(envelope.payload["timestamp"], int)
        assert envelope.payload["timestamp"] > 1_000_000_000_000

    def test_sdk_error_does_not_break_app(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)

        with patch(
            "beacon_sdk.middleware.serialize_exception",
            side_effect=RuntimeError("SDK bug"),
        ):
            response = client.get("/fail")

        # The original ValueError still propagated and resulted in a 500
        assert response.status_code == 500


# ---------------------------------------------------------------------------
# HTTP 4xx capture tests
# ---------------------------------------------------------------------------


class TestHttpErrorCapture:
    def test_4xx_not_captured_when_disabled(self, mock_transport):
        """By default capture_http_errors=False, so 4xx are ignored."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/not-found")

        assert response.status_code == 404
        mock_transport.send.assert_not_called()

    def test_404_captured_as_log_event(self, mock_transport_with_http_errors):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/not-found")

        assert response.status_code == 404
        mock_transport_with_http_errors.send.assert_called_once()
        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        assert envelope.url == "http://localhost:8005/ingest/logs"
        payload = envelope.payload
        assert payload["level"] == "warning"
        assert "404" in payload["message"]
        assert payload["extra"]["status_code"] == 404

    def test_400_captured(self, mock_transport_with_http_errors):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/bad-request")

        assert response.status_code == 400
        mock_transport_with_http_errors.send.assert_called_once()
        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        assert envelope.payload["extra"]["status_code"] == 400

    def test_410_captured(self, mock_transport_with_http_errors):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/gone")

        assert response.status_code == 410
        mock_transport_with_http_errors.send.assert_called_once()
        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        assert envelope.payload["extra"]["status_code"] == 410

    def test_401_excluded_by_default(self, mock_transport_with_http_errors):
        """Auth errors (401) should be excluded from capture."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/unauthorized")

        assert response.status_code == 401
        mock_transport_with_http_errors.send.assert_not_called()

    def test_403_excluded_by_default(self, mock_transport_with_http_errors):
        """Auth errors (403) should be excluded from capture."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/forbidden")

        assert response.status_code == 403
        mock_transport_with_http_errors.send.assert_not_called()

    def test_payload_contains_request_context(self, mock_transport_with_http_errors):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/not-found")

        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        extra = envelope.payload["extra"]
        assert extra["method"] == "GET"
        assert "/not-found" in extra["url"]
        assert isinstance(extra["duration_ms"], int)

    def test_payload_has_service(self, mock_transport_with_http_errors):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/not-found")

        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        assert envelope.payload["service"] == "test-svc"

    def test_2xx_not_captured(self, mock_transport_with_http_errors):
        """Successful responses should never be captured."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/ok")

        assert response.status_code == 200
        mock_transport_with_http_errors.send.assert_not_called()

    def test_5xx_not_captured_as_http_error(self, mock_transport_with_http_errors):
        """500s should be captured via _capture (exception), not _capture_http_error."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/fail")

        assert response.status_code == 500
        # The exception capture sends to /ingest/errors, not /ingest/logs
        mock_transport_with_http_errors.send.assert_called_once()
        envelope = mock_transport_with_http_errors.send.call_args[0][0]
        assert envelope.url == "http://localhost:8005/ingest/errors"

    def test_custom_exclude_set(self):
        """Custom exclude set should override the default."""
        hub = Hub.init(
            dsn=Dsn.parse(DSN),
            config=HubConfig(
                service="test-svc",
                capture_http_errors=True,
                http_error_exclude=frozenset({404, 429}),
            ),
        )
        mock = MagicMock()
        mock.send = MagicMock()
        hub.transport = mock

        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)

        # 404 is excluded in custom config
        client.get("/not-found")
        mock.send.assert_not_called()

        # 401 is NOT excluded in custom config, so it should be captured
        client.get("/unauthorized")
        mock.send.assert_called_once()
        envelope = mock.send.call_args[0][0]
        assert envelope.payload["extra"]["status_code"] == 401


# ---------------------------------------------------------------------------
# capture_exception() with request context tests
# ---------------------------------------------------------------------------


class TestCaptureExceptionWithRequestContext:
    def test_includes_request_data(self, mock_transport):
        """capture_exception inside a request should include request_data."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/manual-capture?q=test")

        assert response.status_code == 404
        # capture_exception sends error event, then middleware captures 4xx (if enabled)
        # With default config (capture_http_errors=False), only the manual capture fires
        mock_transport.send.assert_called_once()
        envelope = mock_transport.send.call_args[0][0]
        assert envelope.url == "http://localhost:8005/ingest/errors"

        payload = envelope.payload
        assert payload["exception_type"] == "LookupError"
        assert payload["exception_value"] == "item not found"
        assert "request_data" in payload
        assert payload["request_data"]["method"] == "GET"
        assert "/manual-capture" in payload["request_data"]["url"]
        assert payload["request_data"]["query_string"] == "q=test"

    def test_includes_duration(self, mock_transport):
        """capture_exception inside a request should include duration_ms."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/manual-capture")

        envelope = mock_transport.send.call_args[0][0]
        assert isinstance(envelope.payload["request_data"]["duration_ms"], int)

    def test_no_request_data_outside_request(self, mock_transport):
        """capture_exception outside a request should have no request_data."""
        try:
            raise ValueError("standalone")
        except ValueError as e:
            beacon_sdk.capture_exception(e)

        envelope = mock_transport.send.call_args[0][0]
        assert "request_data" not in envelope.payload

    def test_includes_service(self, mock_transport):
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/manual-capture")

        envelope = mock_transport.send.call_args[0][0]
        assert envelope.payload["service"] == "test-svc"

    def test_sanitizes_headers(self, mock_transport):
        """Request headers should be sanitized in manual captures too."""
        app = create_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/manual-capture", headers={"Authorization": "Bearer secret"})

        envelope = mock_transport.send.call_args[0][0]
        headers = envelope.payload["request_data"]["headers"]
        assert headers["authorization"] == "[Filtered]"
