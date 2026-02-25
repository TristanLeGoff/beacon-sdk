"""Tests for httpx integration."""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    get_breadcrumbs,
    start_request_breadcrumbs,
)
from beacon_sdk.dsn import Dsn
from beacon_sdk.hub import Hub, HubConfig
from beacon_sdk.integrations.httpx import setup

VALID_DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"


@pytest.fixture()
def hub():
    """Initialize a Hub with a mock transport."""
    h = Hub.init(dsn=Dsn.parse(VALID_DSN), config=HubConfig(service="test-svc"))
    h.transport = MagicMock()
    return h


@pytest.fixture()
def _breadcrumb_ctx():
    token = start_request_breadcrumbs()
    yield
    clear_breadcrumbs(token)


@pytest.fixture()
def _httpx_integration():
    """Set up and tear down httpx integration."""
    teardown = setup()
    yield
    if teardown:
        teardown()


class TestHttpxIntegration:
    def test_sync_client_produces_breadcrumb(
        self, hub, _breadcrumb_ctx, _httpx_integration
    ):
        """Sync httpx.Client calls produce HTTP breadcrumbs."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, text="ok")
        )
        client = httpx.Client(transport=transport)
        response = client.get("https://example.com/api/data")
        client.close()

        assert response.status_code == 200
        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].category == "http"
        assert crumbs[0].message == "GET https://example.com/api/data"
        assert crumbs[0].level == "info"
        assert crumbs[0].data["method"] == "GET"
        assert crumbs[0].data["url"] == "https://example.com/api/data"
        assert crumbs[0].data["status_code"] == 200
        assert "duration_ms" in crumbs[0].data

    def test_error_status_sets_level_error(
        self, hub, _breadcrumb_ctx, _httpx_integration
    ):
        """HTTP 500+ responses produce breadcrumbs with level='error'."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(500, text="error")
        )
        client = httpx.Client(transport=transport)
        client.get("https://example.com/fail")
        client.close()

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].level == "error"
        assert crumbs[0].data["status_code"] == 500

    def test_skips_beacon_ingestion_url(
        self, hub, _breadcrumb_ctx, _httpx_integration
    ):
        """Requests to the Beacon ingestion URL are NOT recorded."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, text="ok")
        )
        client = httpx.Client(transport=transport)
        client.get("http://localhost:8005/ingest/errors")
        client.close()

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 0

    def test_teardown_restores_original(self):
        """After teardown, httpx.Client.__init__ is restored."""
        # Ensure clean state
        from beacon_sdk.integrations import httpx as httpx_integration

        original_init = httpx.Client.__init__
        # Force reset the guard so setup() will actually patch
        httpx_integration._original_client_init = None
        httpx_integration._original_async_client_init = None
        teardown = setup()
        assert teardown is not None
        assert httpx.Client.__init__ is not original_init
        teardown()
        assert httpx.Client.__init__ is original_init


class TestHttpxAsyncIntegration:
    async def test_async_client_produces_breadcrumb(
        self, hub, _breadcrumb_ctx, _httpx_integration
    ):
        """Async httpx.AsyncClient calls produce HTTP breadcrumbs."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, text="ok")
        )
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.get("https://example.com/async-api")

        assert response.status_code == 200
        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].category == "http"
        assert "async-api" in crumbs[0].message
        assert crumbs[0].data["method"] == "GET"
        assert crumbs[0].data["status_code"] == 200
