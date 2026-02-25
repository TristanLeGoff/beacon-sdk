"""Tests for requests library integration."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    get_breadcrumbs,
    start_request_breadcrumbs,
)

# requests is optional — skip all tests if not installed
requests = pytest.importorskip("requests")

from beacon_sdk.integrations.requests import setup  # noqa: E402


@pytest.fixture()
def _breadcrumb_ctx():
    token = start_request_breadcrumbs()
    yield
    clear_breadcrumbs(token)


@pytest.fixture()
def _requests_integration():
    teardown = setup()
    yield
    if teardown:
        teardown()


class TestRequestsIntegration:
    def test_produces_breadcrumb(self, _breadcrumb_ctx, _requests_integration):
        """requests.Session.send() produces HTTP breadcrumbs."""
        with patch("requests.adapters.HTTPAdapter.send") as mock_send:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.headers = {}
            mock_response.is_redirect = False
            mock_response.content = b""
            mock_send.return_value = mock_response

            session = requests.Session()
            session.get("https://example.com/test")

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].category == "http"
        assert crumbs[0].data["method"] == "GET"
        assert "example.com" in crumbs[0].data["url"]
        assert crumbs[0].data["status_code"] == 200
        assert "duration_ms" in crumbs[0].data

    def test_error_status(self, _breadcrumb_ctx, _requests_integration):
        """HTTP 500 responses produce breadcrumbs with level='error'."""
        with patch("requests.adapters.HTTPAdapter.send") as mock_send:
            mock_response = MagicMock()
            mock_response.status_code = 503
            mock_response.headers = {}
            mock_response.is_redirect = False
            mock_response.content = b""
            mock_send.return_value = mock_response

            session = requests.Session()
            session.get("https://example.com/fail")

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].level == "error"

    def test_teardown_restores_original(self):
        """After teardown, requests.Session.send is restored."""
        original_send = requests.Session.send
        teardown = setup()
        assert requests.Session.send is not original_send
        teardown()
        assert requests.Session.send is original_send
