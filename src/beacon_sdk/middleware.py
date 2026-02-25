"""FastAPI/Starlette middleware for automatic exception capture."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    get_breadcrumbs,
    start_request_breadcrumbs,
)
from beacon_sdk.hub import Hub
from beacon_sdk.serializer import (
    make_timestamp,
    serialize_environment,
    serialize_exception,
    serialize_request,
)
from beacon_sdk.transport import Envelope
from beacon_sdk.types import ErrorEventPayload, to_dict


class BeaconMiddleware(BaseHTTPMiddleware):
    """Captures unhandled exceptions and sends them to Beacon."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        hub = Hub.current()
        if hub is None:
            # SDK not initialized -- pass through without capturing
            return await call_next(request)

        # Cache the request body BEFORE call_next() consumes the stream.
        # BaseHTTPMiddleware wraps the request, and after the endpoint reads
        # the body (e.g. Pydantic model parsing), request.body() returns b"".
        try:
            self._cached_body = await request.body()
        except Exception:
            self._cached_body = None

        token = start_request_breadcrumbs()
        self._request_start = time.perf_counter()
        try:
            response = await call_next(request)
            return response
        except Exception as exc:
            await self._capture(hub, request, exc)
            raise
        finally:
            clear_breadcrumbs(token)
            self._cached_body = None

    async def _capture(
        self,
        hub: Hub,
        request: Request,
        exc: Exception,
    ) -> None:
        """Serialize the exception and send it through the transport.

        This method must never raise -- if serialization or sending fails,
        swallow the error silently so the original exception propagates
        unchanged.
        """
        try:
            # Serialize all components
            duration_ms = int((time.perf_counter() - self._request_start) * 1000)
            exception_type, exception_value, frames = serialize_exception(exc)
            request_data = await serialize_request(
                request, cached_body=self._cached_body, duration_ms=duration_ms
            )
            environment = serialize_environment()

            # Collect breadcrumbs from this request
            breadcrumbs = get_breadcrumbs()

            # Build the payload
            payload = ErrorEventPayload(
                exception_type=exception_type,
                exception_value=exception_value,
                traceback=frames,
                request_data=request_data,
                environment=environment,
                breadcrumbs=breadcrumbs if breadcrumbs else None,
                service=hub.config.service,
                level="error",
                timestamp=make_timestamp(),
            )

            # Send through transport
            envelope = Envelope(
                url=hub.dsn.errors_url,
                payload=to_dict(payload),
            )
            hub.transport.send(envelope)
        except Exception:
            # Never let SDK errors interfere with the host application.
            # Silently swallow -- the original exception will still propagate.
            pass
