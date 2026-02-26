"""Integration tests: scope context in log handler, middleware, capture_message."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

import beacon_sdk
from beacon_sdk.dsn import Dsn
from beacon_sdk.hub import Hub, HubConfig
from beacon_sdk.logging import BeaconLogHandler
from beacon_sdk.middleware import BeaconMiddleware
from beacon_sdk.scope import (
    Scope,
    get_current_scope,
    pop_scope,
    push_scope,
    set_extra,
)

DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=testkey123"


@pytest.fixture()
def hub() -> Hub:
    """Initialize a Hub with a mock transport."""
    h = Hub.init(dsn=Dsn.parse(DSN), config=HubConfig(service="test-svc"))
    h.transport = MagicMock()
    return h


@pytest.fixture()
def handler() -> BeaconLogHandler:
    return BeaconLogHandler(level=logging.DEBUG)


@pytest.fixture()
def logger(handler: BeaconLogHandler) -> logging.Logger:
    log = logging.getLogger("test.scope.integration")
    log.addHandler(handler)
    log.setLevel(logging.DEBUG)
    yield log
    log.removeHandler(handler)


# ---------------------------------------------------------------------------
# Log handler enrichment tests
# ---------------------------------------------------------------------------


class TestLogHandlerEnrichment:
    def test_log_with_scope_has_trace_id(self, hub: Hub, logger: logging.Logger):
        """Log emitted inside a scope gets trace_id."""
        scope = Scope(
            trace_id="abc123def456", http_method="GET", http_route="/api/test"
        )
        token = push_scope(scope)
        try:
            logger.warning("test message")
        finally:
            pop_scope(token)

        envelope = hub.transport.send.call_args[0][0]
        payload = envelope.payload
        assert payload["trace_id"] == "abc123def456"
        assert payload["http_method"] == "GET"
        assert payload["http_route"] == "/api/test"

    def test_log_with_scope_and_extra_user_id(self, hub: Hub, logger: logging.Logger):
        """Log emitted after set_extra with user_id has user_id promoted."""
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "user-42"})
            logger.warning("with user")
        finally:
            pop_scope(token)

        payload = hub.transport.send.call_args[0][0].payload
        assert payload["user_id"] == "user-42"
        assert payload["extra"]["user_id"] == "user-42"

    def test_scope_extras_merged_into_log_extra(self, hub: Hub, logger: logging.Logger):
        """Scope extras appear in the log payload's extra dict."""
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "42", "project_id": "p1"})
            logger.warning("msg", extra={"request_id": "r1"})
        finally:
            pop_scope(token)

        payload = hub.transport.send.call_args[0][0].payload
        assert payload["extra"]["user_id"] == "42"
        assert payload["extra"]["project_id"] == "p1"
        assert payload["extra"]["request_id"] == "r1"

    def test_per_log_extra_overrides_scope_extra(self, hub: Hub, logger: logging.Logger):
        """Per-log extra value wins over scope-level extra for the same key."""
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "scope-user"})
            logger.warning("msg", extra={"user_id": "override"})
        finally:
            pop_scope(token)

        payload = hub.transport.send.call_args[0][0].payload
        assert payload["extra"]["user_id"] == "override"
        assert payload["user_id"] == "override"

    def test_log_without_scope_has_caller_only(self, hub: Hub, logger: logging.Logger):
        """Log emitted outside a scope gets caller_* but no trace_id/user."""
        logger.warning("outside scope")

        payload = hub.transport.send.call_args[0][0].payload
        assert "trace_id" not in payload
        assert "user_id" not in payload
        assert "http_method" not in payload
        assert "caller_file" in payload
        assert "caller_function" in payload
        assert "caller_line" in payload

    def test_caller_info_always_present(self, hub: Hub, logger: logging.Logger):
        """All logs carry caller_file, caller_function, caller_line."""
        logger.warning("caller test")

        payload = hub.transport.send.call_args[0][0].payload
        assert payload["caller_file"].endswith(".py")
        assert isinstance(payload["caller_function"], str)
        assert isinstance(payload["caller_line"], int)
        assert payload["caller_line"] > 0


# ---------------------------------------------------------------------------
# capture_message with scope tests
# ---------------------------------------------------------------------------


class TestCaptureMessageWithScope:
    def test_capture_message_reads_scope(self, hub: Hub):
        """capture_message() picks up scope context."""
        scope = Scope(trace_id="cm-trace", http_method="POST", http_route="/api/users")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "99"})
            beacon_sdk.capture_message("manual log", level="info")
        finally:
            pop_scope(token)

        payload = hub.transport.send.call_args[0][0].payload
        assert payload["trace_id"] == "cm-trace"
        assert payload["http_method"] == "POST"
        assert payload["http_route"] == "/api/users"
        assert payload["user_id"] == "99"

    def test_capture_message_without_scope(self, hub: Hub):
        """capture_message() outside a scope sends no context fields."""
        beacon_sdk.capture_message("no scope")

        payload = hub.transport.send.call_args[0][0].payload
        assert "trace_id" not in payload
        assert "user_id" not in payload


# ---------------------------------------------------------------------------
# Middleware scope lifecycle tests
# ---------------------------------------------------------------------------


def create_scope_test_app() -> FastAPI:
    """Create a minimal FastAPI app that exposes scope state for testing."""
    app = FastAPI()
    app.add_middleware(BeaconMiddleware)

    @app.get("/check-scope")
    async def check_scope():
        scope = get_current_scope()
        if scope is None:
            return {"has_scope": False}
        return {
            "has_scope": True,
            "trace_id": scope.trace_id,
            "http_method": scope.http_method,
            "http_route": scope.http_route,
        }

    @app.get("/with-extra")
    async def with_extra():
        set_extra({"user_id": "u1"})
        scope = get_current_scope()
        return {
            "extras": scope.extras if scope else None,
        }

    @app.get("/fail-with-scope")
    async def fail_with_scope():
        raise ValueError("boom")

    return app


class TestMiddlewareScopeLifecycle:
    def test_scope_created_during_request(self, hub: Hub):
        """Middleware creates a scope with trace_id and HTTP info."""
        app = create_scope_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/check-scope")

        data = response.json()
        assert data["has_scope"] is True
        assert len(data["trace_id"]) == 32  # UUID4 hex
        assert data["http_method"] == "GET"

    def test_scope_cleared_after_request(self, hub: Hub):
        """Scope is None outside of a request."""
        app = create_scope_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        client.get("/check-scope")

        # After the request, scope should be cleared
        assert get_current_scope() is None

    def test_trace_id_unique_per_request(self, hub: Hub):
        """Each request gets a unique trace_id."""
        app = create_scope_test_app()
        client = TestClient(app, raise_server_exceptions=False)

        r1 = client.get("/check-scope").json()
        r2 = client.get("/check-scope").json()

        assert r1["trace_id"] != r2["trace_id"]

    def test_scope_cleaned_on_exception(self, hub: Hub):
        """Scope is cleaned up even when the request handler raises."""
        app = create_scope_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/fail-with-scope")

        assert response.status_code == 500
        assert get_current_scope() is None

    def test_set_extra_during_request(self, hub: Hub):
        """set_extra() works inside a middleware-managed scope."""
        app = create_scope_test_app()
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/with-extra")

        data = response.json()
        assert data["extras"] == {"user_id": "u1"}
