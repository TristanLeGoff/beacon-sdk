"""Shared test fixtures for Beacon SDK tests."""

import pytest

VALID_DSN = "http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"
VALID_DSN_HTTPS = "https://beacon.example.com/ingest/550e8400-e29b-41d4-a716-446655440000?key=abc123def456"


@pytest.fixture(autouse=True)
def reset_hub():
    """Ensure Hub is reset between tests."""
    yield
    from beacon_sdk.hub import Hub

    Hub.reset()
