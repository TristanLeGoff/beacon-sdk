"""DSN parser for Beacon monitoring platform."""

from __future__ import annotations

import dataclasses
from urllib.parse import parse_qs, urlparse


class InvalidDsnError(ValueError):
    """Raised when a DSN string cannot be parsed."""


@dataclasses.dataclass(frozen=True, slots=True)
class Dsn:
    """Parsed Beacon DSN containing ingestion endpoint details.

    DSN format: {scheme}://{host}/ingest/{project_id}?key={public_key}
    """

    base_url: str  # "http://localhost:8005"
    project_id: str  # "550e8400-..." (kept as string, not UUID)
    public_key: str  # "a1b2c3d4e5f6..."

    @classmethod
    def parse(cls, dsn: str) -> Dsn:
        """Parse a Beacon DSN URL into its components.

        Args:
            dsn: A full DSN URL string.

        Returns:
            A Dsn instance with extracted components.

        Raises:
            InvalidDsnError: If the DSN is malformed or missing required parts.
        """
        parsed = urlparse(dsn)

        # Validate scheme
        if parsed.scheme not in ("http", "https"):
            raise InvalidDsnError("DSN must use http or https scheme")

        # Validate host
        if not parsed.netloc:
            raise InvalidDsnError("DSN is missing host")

        # Build base URL
        base_url = f"{parsed.scheme}://{parsed.netloc}"

        # Extract project_id from path
        # Expected format: /ingest/{project_id}
        path = parsed.path
        if not path.startswith("/ingest/"):
            raise InvalidDsnError("DSN path must be /ingest/<project_id>")

        # Split the path after /ingest/ and ensure there's exactly one segment
        path_after_ingest = path[len("/ingest/") :]
        if not path_after_ingest or "/" in path_after_ingest:
            raise InvalidDsnError("DSN path must be /ingest/<project_id>")

        project_id = path_after_ingest

        # Extract public_key from query parameter
        query_params = parse_qs(parsed.query)
        key_values = query_params.get("key", [])
        if not key_values or not key_values[0]:
            raise InvalidDsnError("DSN is missing 'key' query parameter")

        public_key = key_values[0]

        return cls(base_url=base_url, project_id=project_id, public_key=public_key)

    @property
    def errors_url(self) -> str:
        """URL for submitting error events."""
        return f"{self.base_url}/ingest/errors"

    @property
    def logs_url(self) -> str:
        """URL for submitting log events."""
        return f"{self.base_url}/ingest/logs"

    @property
    def auth_headers(self) -> dict[str, str]:
        """Authentication headers for ingestion requests."""
        return {"X-Beacon-Key": self.public_key}
