"""Beacon SDK — monitoring client for FastAPI applications."""

from __future__ import annotations

import logging as _logging
import sys
import time

from beacon_sdk.breadcrumbs import (
    add_breadcrumb,  # noqa: F401 (re-exported)
    get_breadcrumbs,
    get_request_context,
)
from beacon_sdk.dsn import Dsn, InvalidDsnError  # noqa: F401 (re-exported)
from beacon_sdk.hub import Hub, HubConfig
from beacon_sdk.integrations import setup_integrations, teardown_integrations
from beacon_sdk.logging import BeaconLogHandler, BreadcrumbLogHandler
from beacon_sdk.scope import (  # noqa: F401 (re-exported)
    get_current_scope,
    set_extra,
)
from beacon_sdk.serializer import (
    serialize_environment,
    serialize_exception,
    serialize_request_sync,
)
from beacon_sdk.trace import trace  # noqa: F401 (re-exported)
from beacon_sdk.transport import Envelope
from beacon_sdk.types import (
    ErrorEventPayload,
    LogEventPayload,
    to_dict,
)

__version__ = "0.1.0"

__all__ = [
    "init",
    "capture_exception",
    "capture_message",
    "add_breadcrumb",
    "set_extra",
    "trace",
    "shutdown",
    "get_middleware",
    "__version__",
]


_log_handler: BeaconLogHandler | None = None
_breadcrumb_handler: BreadcrumbLogHandler | None = None


def _utc_now_ms() -> int:
    """Return the current UTC time as milliseconds since epoch."""
    return int(time.time() * 1000)


def init(
    dsn: str | None = None,
    *,
    service: str | None = None,
    max_queue_size: int = 1000,
    batch_size: int = 50,
    flush_interval: float = 5.0,
    log_level: int = _logging.WARNING,
    capture_http_errors: bool = False,
    http_error_exclude: set[int] | frozenset[int] | None = None,
) -> None:
    """Initialize the Beacon SDK.

    If dsn is None or empty string, the SDK enters dry-run mode where all
    operations are no-ops. This is safe for test environments.

    Args:
        dsn: Beacon DSN URL (e.g. "http://host/ingest/<project_id>?key=<key>").
             Pass None or "" for dry-run mode.
        service: Service name attached to all events (e.g. "my-api").
        max_queue_size: Maximum events buffered before dropping. Default 1000.
        batch_size: Events per flush batch. Default 50.
        flush_interval: Seconds between flush cycles. Default 5.0.
        log_level: Minimum logging level to capture. Default logging.WARNING.
        capture_http_errors: Capture 4xx HTTP responses as log events. Default False.
        http_error_exclude: Status codes to exclude from capture (e.g. auth errors).
                            Default {401, 403}.
    """
    global _log_handler, _breadcrumb_handler

    # Dry-run mode: do not create a Hub
    if not dsn:
        return

    # Remove previous handlers if re-initializing
    root_logger = _logging.getLogger()
    if _log_handler is not None:
        root_logger.removeHandler(_log_handler)
        _log_handler = None
    if _breadcrumb_handler is not None:
        root_logger.removeHandler(_breadcrumb_handler)
        _breadcrumb_handler = None

    parsed_dsn = Dsn.parse(dsn)

    excluded = frozenset(http_error_exclude) if http_error_exclude is not None else frozenset({401, 403})

    config = HubConfig(
        service=service,
        max_queue_size=max_queue_size,
        batch_size=batch_size,
        flush_interval=flush_interval,
        capture_http_errors=capture_http_errors,
        http_error_exclude=excluded,
    )

    Hub.init(dsn=parsed_dsn, config=config)

    # Attach log handler (sends logs to server at configured level)
    _log_handler = BeaconLogHandler(level=log_level)
    root_logger.addHandler(_log_handler)

    # Attach breadcrumb handler (captures ALL logs as breadcrumbs at DEBUG).
    # The root logger's own level gates which records reach handlers.
    # We lower it so INFO/DEBUG records reach our BreadcrumbLogHandler.
    # Existing handlers are unaffected because they have their own level set.
    # If other handlers rely on the root level for filtering (no explicit
    # level set), we preserve their behavior by giving them the old level.
    _breadcrumb_handler = BreadcrumbLogHandler()
    root_logger.addHandler(_breadcrumb_handler)
    if root_logger.level > _logging.DEBUG:
        prev_level = root_logger.level
        for h in root_logger.handlers:
            if h is not _log_handler and h is not _breadcrumb_handler:
                if h.level == _logging.NOTSET:
                    h.setLevel(prev_level)
        root_logger.setLevel(_logging.DEBUG)

    # Install auto-detected integrations (httpx, requests, aiohttp, etc.)
    setup_integrations()


def capture_exception(exc: BaseException | None = None) -> None:
    """Capture an exception and send it to Beacon.

    If exc is None, captures the current exception from sys.exc_info().
    No-op if the SDK is not initialized.

    When called inside a request handled by BeaconMiddleware, the error
    event automatically includes request context (method, URL, headers,
    duration) and breadcrumbs (execution timeline).

    Args:
        exc: The exception to capture. If None, uses sys.exc_info().
    """
    hub = Hub.current()
    if hub is None:
        return

    if exc is None:
        exc_type, exc_value, exc_tb = sys.exc_info()
        if exc_value is None:
            # No active exception — nothing to capture
            return
    else:
        exc_value = exc

    # Serialize exception
    exception_type, exception_value, frames = serialize_exception(exc_value)

    # Build environment data
    environment = serialize_environment()

    # Enrich with request context + breadcrumbs if inside a request
    request_data = None
    breadcrumbs_list = None
    req_ctx = get_request_context()
    if req_ctx is not None:
        try:
            duration_ms = int((time.time() - req_ctx.start_time) * 1000)
            request_data = serialize_request_sync(
                req_ctx.request,
                cached_body=req_ctx.cached_body,
                duration_ms=duration_ms,
            )
        except Exception:
            pass
        breadcrumbs_raw = get_breadcrumbs()
        breadcrumbs_list = breadcrumbs_raw if breadcrumbs_raw else None

    # Build the payload
    payload = ErrorEventPayload(
        exception_type=exception_type,
        exception_value=exception_value,
        traceback=frames,
        request_data=request_data,
        environment=environment,
        breadcrumbs=breadcrumbs_list,
        service=hub.config.service,
        level="error",
        timestamp=_utc_now_ms(),
    )

    # Send through transport
    envelope = Envelope(
        url=hub.dsn.errors_url,
        payload=to_dict(payload),
    )
    hub.transport.send(envelope)


def capture_message(message: str, *, level: str = "info") -> None:
    """Send a log message to Beacon.

    No-op if the SDK is not initialized.

    Args:
        message: The log message text.
        level: Log level string (e.g. "info", "warning", "error"). Default "info".
    """
    hub = Hub.current()
    if hub is None:
        return

    # Merge scope extras
    scope = get_current_scope()
    extra = None
    if scope is not None and scope.extras:
        extra = dict(scope.extras)

    payload = LogEventPayload(
        level=level,
        message=message,
        service=hub.config.service,
        timestamp=_utc_now_ms(),
        extra=extra or None,
    )

    # Enrich with scope context (trace_id, HTTP)
    if scope is not None:
        payload.trace_id = scope.trace_id
        payload.http_method = scope.http_method
        payload.http_route = scope.http_route

    # Promote user_id from extras to dedicated field
    if extra and "user_id" in extra:
        payload.user_id = str(extra["user_id"])

    envelope = Envelope(
        url=hub.dsn.logs_url,
        payload=to_dict(payload),
    )
    hub.transport.send(envelope)


async def shutdown() -> None:
    """Flush pending events and shut down the SDK.

    Removes the log handler from the root logger, flushes and closes the
    transport. Safe to call multiple times or when SDK is not initialized.
    """
    global _log_handler, _breadcrumb_handler

    # Tear down integrations (restore monkey-patches)
    teardown_integrations()

    # Remove log handlers from root logger
    root_logger = _logging.getLogger()
    if _log_handler is not None:
        root_logger.removeHandler(_log_handler)
        _log_handler = None
    if _breadcrumb_handler is not None:
        root_logger.removeHandler(_breadcrumb_handler)
        _breadcrumb_handler = None

    # Shut down the hub's transport
    await Hub.shutdown()


def get_middleware() -> type:
    """Return the BeaconMiddleware class for use with FastAPI.

    Usage:
        app.add_middleware(beacon_sdk.get_middleware())

    Returns the middleware class (not an instance). FastAPI's add_middleware()
    handles instantiation.

    Returns:
        The BeaconMiddleware class.
    """
    from beacon_sdk.middleware import BeaconMiddleware

    return BeaconMiddleware
