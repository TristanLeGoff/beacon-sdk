"""Async transport for buffering and sending events to the Beacon platform."""

from __future__ import annotations

import asyncio
import dataclasses
import warnings

import httpx

from beacon_sdk.dsn import Dsn


@dataclasses.dataclass(slots=True)
class Envelope:
    """A single event waiting to be sent."""

    url: str  # Target URL (errors_url or logs_url)
    payload: dict  # JSON-serializable dict (already run through to_dict())


class AsyncTransport:
    """Batches and sends events to the Beacon ingestion API.

    Events are enqueued via the synchronous ``send()`` method and flushed
    in a background asyncio task at a configurable interval.  On failure
    or buffer overflow, events are silently dropped.
    """

    def __init__(
        self,
        dsn: Dsn,
        *,
        max_queue_size: int = 1000,
        batch_size: int = 50,
        flush_interval: float = 5.0,
    ) -> None:
        self._dsn = dsn
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._queue: asyncio.Queue[Envelope] = asyncio.Queue(maxsize=max_queue_size)
        self._client: httpx.AsyncClient | None = None
        self._flush_task: asyncio.Task | None = None
        self._warned = False  # Track whether we've already warned about failures
        self._closed = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def send(self, envelope: Envelope) -> None:
        """Enqueue an event for later delivery.

        This is a **synchronous** method so that callers (including the
        synchronous logging handler ``emit()``) can use it without ``await``.
        The actual I/O is deferred to the background flush task.
        """
        if self._closed:
            return

        try:
            self._queue.put_nowait(envelope)
        except asyncio.QueueFull:
            if not self._warned:
                warnings.warn(
                    "Beacon SDK: event buffer full, dropping events",
                    stacklevel=2,
                )
                self._warned = True
            return

        # Lazily start the background flush loop.
        if self._flush_task is None or self._flush_task.done():
            try:
                asyncio.get_running_loop().create_task(self._ensure_running())
            except RuntimeError:
                # No event loop running (e.g. called from sync context in tests).
                pass

    async def shutdown(self) -> None:
        """Flush remaining events, cancel the flush task, and close the HTTP client.

        Called when the host application shuts down.
        """
        self._closed = True

        if self._flush_task is not None and not self._flush_task.done():
            # Final flush with a 2-second timeout.
            try:
                await asyncio.wait_for(self._flush(), timeout=2.0)
            except TimeoutError:
                pass

            self._flush_task.cancel()
            await asyncio.gather(self._flush_task, return_exceptions=True)

        if self._client is not None:
            await self._client.aclose()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _ensure_running(self) -> None:
        """Create the HTTP client and the flush-loop task if not already running."""
        if self._flush_task is not None and not self._flush_task.done():
            return

        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=5.0,
                    read=10.0,
                    write=10.0,
                    pool=5.0,
                ),
            )

        self._flush_task = asyncio.create_task(self._flush_loop())

    async def _flush_loop(self) -> None:
        """Run indefinitely, flushing batches at a fixed interval."""
        while True:
            await asyncio.sleep(self._flush_interval)
            await self._flush()

    async def _flush(self) -> None:
        """Drain up to ``_batch_size`` items from the queue and send them."""
        batch: list[Envelope] = []
        for _ in range(self._batch_size):
            try:
                batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        if not batch:
            return

        # Group envelopes by target URL.
        grouped: dict[str, list[dict]] = {}
        for envelope in batch:
            grouped.setdefault(envelope.url, []).append(envelope.payload)

        for url, payloads in grouped.items():
            await self._send_batch(url, payloads)

    async def _send_batch(self, url: str, payloads: list[dict]) -> None:
        """POST each payload individually to *url*."""
        for payload in payloads:
            try:
                response = await self._client.post(
                    url,
                    json=payload,
                    headers=self._dsn.auth_headers,
                )
                response.raise_for_status()
            except Exception:
                if not self._warned:
                    warnings.warn(
                        "Beacon SDK: failed to send event, dropping",
                        stacklevel=2,
                    )
                    self._warned = True
