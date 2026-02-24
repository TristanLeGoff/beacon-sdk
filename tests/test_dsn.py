"""Tests for the DSN parser."""

import dataclasses

import pytest

from beacon_sdk.dsn import Dsn, InvalidDsnError
from tests.conftest import VALID_DSN, VALID_DSN_HTTPS


class TestDsnParse:
    """Tests for Dsn.parse()."""

    def test_parse_valid_dsn(self):
        """A valid HTTP DSN is parsed into its components."""
        dsn = Dsn.parse(VALID_DSN)
        assert dsn.base_url == "http://localhost:8005"
        assert dsn.project_id == "550e8400-e29b-41d4-a716-446655440000"
        assert dsn.public_key == "abc123def456"

    def test_parse_https_dsn(self):
        """An HTTPS DSN is parsed correctly."""
        dsn = Dsn.parse(VALID_DSN_HTTPS)
        assert dsn.base_url == "https://beacon.example.com"
        assert dsn.project_id == "550e8400-e29b-41d4-a716-446655440000"
        assert dsn.public_key == "abc123def456"

    def test_errors_url(self):
        """errors_url property returns the correct ingestion URL."""
        dsn = Dsn.parse(VALID_DSN)
        assert dsn.errors_url == "http://localhost:8005/ingest/errors"

    def test_logs_url(self):
        """logs_url property returns the correct ingestion URL."""
        dsn = Dsn.parse(VALID_DSN)
        assert dsn.logs_url == "http://localhost:8005/ingest/logs"

    def test_auth_headers(self):
        """auth_headers property returns the X-Beacon-Key header."""
        dsn = Dsn.parse(VALID_DSN)
        assert dsn.auth_headers == {"X-Beacon-Key": "abc123def456"}

    def test_missing_key_param(self):
        """A DSN without a key query parameter raises InvalidDsnError."""
        with pytest.raises(InvalidDsnError, match="missing 'key' query parameter"):
            Dsn.parse("http://localhost:8005/ingest/abc")

    def test_missing_host(self):
        """A DSN without a host raises InvalidDsnError."""
        with pytest.raises(InvalidDsnError, match="missing host"):
            Dsn.parse("http:///ingest/abc?key=k")

    def test_invalid_scheme(self):
        """A DSN with a non-HTTP scheme raises InvalidDsnError."""
        with pytest.raises(InvalidDsnError, match="http or https scheme"):
            Dsn.parse("ftp://host/ingest/abc?key=k")

    def test_invalid_path(self):
        """A DSN with an incorrect path raises InvalidDsnError."""
        with pytest.raises(InvalidDsnError, match="/ingest/<project_id>"):
            Dsn.parse("http://host/wrong/abc?key=k")

    def test_dsn_is_frozen(self):
        """A parsed DSN is immutable (frozen dataclass)."""
        dsn = Dsn.parse(VALID_DSN)
        with pytest.raises(dataclasses.FrozenInstanceError):
            dsn.base_url = "http://other"
