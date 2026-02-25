"""Tests for aiohttp integration."""

from __future__ import annotations

import pytest

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    start_request_breadcrumbs,
)

# aiohttp is optional — skip all tests if not installed
aiohttp = pytest.importorskip("aiohttp")

from beacon_sdk.integrations.aiohttp import setup  # noqa: E402


@pytest.fixture()
def _breadcrumb_ctx():
    token = start_request_breadcrumbs()
    yield
    clear_breadcrumbs(token)


@pytest.fixture()
def _aiohttp_integration():
    teardown = setup()
    yield
    if teardown:
        teardown()


class TestAiohttpIntegration:
    def test_teardown_restores_original(self):
        """After teardown, aiohttp.ClientSession.__init__ is restored."""
        original_init = aiohttp.ClientSession.__init__
        teardown = setup()
        assert aiohttp.ClientSession.__init__ is not original_init
        teardown()
        assert aiohttp.ClientSession.__init__ is original_init
