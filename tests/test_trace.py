"""Tests for the @beacon_sdk.trace decorator."""

from __future__ import annotations

import pytest

from beacon_sdk.breadcrumbs import get_breadcrumbs, start_request_breadcrumbs
from beacon_sdk.trace import trace


@pytest.fixture(autouse=True)
def _breadcrumb_ctx():
    """Start a breadcrumb context for each test."""
    token = start_request_breadcrumbs()
    yield
    from beacon_sdk.breadcrumbs import clear_breadcrumbs

    clear_breadcrumbs(token)


class TestTraceSyncFunction:
    def test_records_breadcrumb(self):
        @trace
        def add(a, b):
            return a + b

        result = add(1, 2)
        assert result == 3

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].category == "function"
        assert "add" in crumbs[0].message
        assert "test_records_breadcrumb" in crumbs[0].message
        assert crumbs[0].level == "info"
        assert "duration_ms" in crumbs[0].data
        assert isinstance(crumbs[0].data["duration_ms"], int)

    def test_preserves_function_name(self):
        @trace
        def my_function():
            """My docstring."""
            pass

        assert my_function.__name__ == "my_function"
        assert my_function.__doc__ == "My docstring."

    def test_failed_function_records_error(self):
        @trace
        def failing():
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            failing()

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].level == "error"
        assert crumbs[0].data["status"] == "error"
        assert "duration_ms" in crumbs[0].data


class TestTraceAsyncFunction:
    async def test_records_breadcrumb(self):
        @trace
        async def fetch_data():
            return {"key": "value"}

        result = await fetch_data()
        assert result == {"key": "value"}

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].category == "function"
        assert "fetch_data" in crumbs[0].message
        assert crumbs[0].level == "info"
        assert "duration_ms" in crumbs[0].data

    async def test_preserves_function_name(self):
        @trace
        async def async_fn():
            """Async docstring."""
            pass

        assert async_fn.__name__ == "async_fn"
        assert async_fn.__doc__ == "Async docstring."

    async def test_failed_async_function_records_error(self):
        @trace
        async def failing_async():
            raise ValueError("async boom")

        with pytest.raises(ValueError, match="async boom"):
            await failing_async()

        crumbs = get_breadcrumbs()
        assert len(crumbs) == 1
        assert crumbs[0].level == "error"
        assert crumbs[0].data["status"] == "error"


class TestTraceReturnValue:
    def test_returns_value_from_sync(self):
        @trace
        def compute():
            return 42

        assert compute() == 42

    async def test_returns_value_from_async(self):
        @trace
        async def compute_async():
            return 99

        assert await compute_async() == 99
