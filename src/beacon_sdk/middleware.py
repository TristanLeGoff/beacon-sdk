"""FastAPI/Starlette middleware for automatic exception capture."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match

from beacon_sdk.breadcrumbs import (
    RequestContext,
    clear_breadcrumbs,
    clear_request_context,
    get_breadcrumbs,
    set_request_context,
    start_request_breadcrumbs,
)
from beacon_sdk.hub import Hub
from beacon_sdk.scope import Scope, get_current_scope, pop_scope, push_scope
from beacon_sdk.serializer import (
    make_timestamp,
    serialize_environment,
    serialize_exception,
    serialize_request,
)
from beacon_sdk.transport import Envelope
from beacon_sdk.types import ErrorEventPayload, LogEventPayload, to_dict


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
        req_ctx = RequestContext(
            request=request,
            cached_body=self._cached_body,
            start_time=self._request_start,
        )
        req_token = set_request_context(req_ctx)

        # Push request-scoped context (trace_id, HTTP info).
        # With BaseHTTPMiddleware, request.scope["route"] is not yet set
        # before call_next(), so we resolve the route manually.
        route_path: str | None = None
        for route in request.app.routes:
            match, _ = route.matches(request.scope)
            if match == Match.FULL:
                route_path = getattr(route, "path", None)
                break

        scope = Scope(
            trace_id=uuid.uuid4().hex,
            http_method=request.method,
            http_route=route_path,
        )
        scope_token = push_scope(scope)

        try:
            response = await call_next(request)
            if self._should_capture_http_error(hub, response.status_code):
                await self._capture_http_error(hub, request, response.status_code)
            return response
        except Exception as exc:
            await self._capture(hub, request, exc)
            raise
        finally:
            pop_scope(scope_token)
            clear_request_context(req_token)
            clear_breadcrumbs(token)
            self._cached_body = None

    @staticmethod
    def _should_capture_http_error(hub: Hub, status_code: int) -> bool:
        """Return True if the status code is a 4xx that should be captured."""
        config = hub.config
        return (
            config.capture_http_errors
            and 400 <= status_code < 500
            and status_code not in config.http_error_exclude
        )

    async def _capture_http_error(
        self,
        hub: Hub,
        request: Request,
        status_code: int,
    ) -> None:
        """Capture a 4xx HTTP response as a log event.

        Sends the request context to the logs ingestion endpoint so 4xx
        errors appear in the log explorer. Must never raise.
        """
        try:
            duration_ms = int((time.perf_counter() - self._request_start) * 1000)
            request_data = await serialize_request(
                request, cached_body=self._cached_body, duration_ms=duration_ms
            )

            route = request_data.route or request.url.path
            message = f"HTTP {status_code} on {request.method} {route}"

            payload = LogEventPayload(
                level="warning",
                message=message,
                service=hub.config.service,
                timestamp=make_timestamp(),
                extra={
                    "status_code": status_code,
                    "method": request_data.method,
                    "url": request_data.url,
                    "route": request_data.route,
                    "duration_ms": request_data.duration_ms,
                },
            )

            # Enrich with scope context
            current_scope = get_current_scope()
            if current_scope is not None:
                payload.trace_id = current_scope.trace_id
                payload.http_method = current_scope.http_method
                payload.http_route = current_scope.http_route
                if current_scope.user:
                    payload.user_id = str(current_scope.user.get("id", ""))
                    payload.user_data = current_scope.user

            envelope = Envelope(
                url=hub.dsn.logs_url,
                payload=to_dict(payload),
            )
            hub.transport.send(envelope)
        except Exception:
            pass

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
