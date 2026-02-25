"""Central state container for the Beacon SDK."""

from __future__ import annotations

import dataclasses

from beacon_sdk.dsn import Dsn
from beacon_sdk.transport import AsyncTransport


@dataclasses.dataclass
class HubConfig:
    """SDK configuration options."""

    service: str | None = None
    max_queue_size: int = 1000
    batch_size: int = 50
    flush_interval: float = 5.0
    capture_http_errors: bool = False
    http_error_exclude: frozenset[int] = dataclasses.field(
        default_factory=lambda: frozenset({401, 403})
    )


class Hub:
    """Central state container for the Beacon SDK.

    The Hub is a module-level singleton that holds the parsed DSN,
    SDK configuration, and the async transport used to send events
    to the Beacon platform.
    """

    _instance: Hub | None = None  # class-level singleton

    def __init__(self, dsn: Dsn, config: HubConfig) -> None:
        self.dsn = dsn
        self.config = config
        self.transport = AsyncTransport(
            dsn=dsn,
            max_queue_size=config.max_queue_size,
            batch_size=config.batch_size,
            flush_interval=config.flush_interval,
        )

    @classmethod
    def current(cls) -> Hub | None:
        """Return the current hub, or None if not initialized."""
        return cls._instance

    @classmethod
    def init(cls, dsn: Dsn, config: HubConfig) -> Hub:
        """Create (or replace) the global hub."""
        cls._instance = cls(dsn=dsn, config=config)
        return cls._instance

    @classmethod
    async def shutdown(cls) -> None:
        """Shut down the transport of the current hub."""
        if cls._instance and cls._instance.transport:
            await cls._instance.transport.shutdown()

    @classmethod
    def reset(cls) -> None:
        """Clear the global hub. Used in tests."""
        cls._instance = None
