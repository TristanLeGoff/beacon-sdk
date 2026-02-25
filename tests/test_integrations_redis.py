"""Tests for Redis integration."""

from __future__ import annotations

import pytest

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    start_request_breadcrumbs,
)

# redis is optional — skip all tests if not installed
redis_lib = pytest.importorskip("redis")

from beacon_sdk.integrations.redis import setup  # noqa: E402


@pytest.fixture()
def _breadcrumb_ctx():
    token = start_request_breadcrumbs()
    yield
    clear_breadcrumbs(token)


@pytest.fixture()
def _redis_integration():
    teardown = setup()
    yield
    if teardown:
        teardown()


class TestRedisIntegration:
    def test_teardown_restores_original(self):
        """After teardown, redis.Redis.execute_command is restored."""
        original = redis_lib.Redis.execute_command
        teardown = setup()
        assert redis_lib.Redis.execute_command is not original
        teardown()
        assert redis_lib.Redis.execute_command is original
