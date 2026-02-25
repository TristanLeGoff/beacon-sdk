"""Shared test fixtures for Beacon SDK tests."""

import pytest

VALID_DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"
VALID_DSN_HTTPS = "https://beacon.example.com/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"


@pytest.fixture(autouse=True)
def reset_hub():
    """Ensure Hub and integrations are reset between tests."""
    yield
    from beacon_sdk.hub import Hub
    from beacon_sdk.integrations import teardown_integrations

    teardown_integrations()
    _force_reset_httpx_integration()
    Hub.reset()


def _force_reset_httpx_integration():
    """Force-reset httpx monkey-patches even if teardown wasn't tracked."""
    import httpx as _httpx

    from beacon_sdk.integrations import httpx as _httpx_int

    if _httpx_int._original_client_init is not None:
        _httpx.Client.__init__ = _httpx_int._original_client_init
        _httpx.AsyncClient.__init__ = _httpx_int._original_async_client_init
        _httpx_int._original_client_init = None
        _httpx_int._original_async_client_init = None
