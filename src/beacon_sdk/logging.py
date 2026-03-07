"""Beacon SDK logging handler."""

from __future__ import annotations

import logging as _logging

from beacon_sdk.breadcrumbs import add_breadcrumb
from beacon_sdk.hub import Hub
from beacon_sdk.scope import get_current_scope
from beacon_sdk.transport import Envelope
from beacon_sdk.types import LogEventPayload, to_dict

# Standard LogRecord attributes that should NOT be included in "extra".
# This is the set of attributes that exist on every LogRecord by default.
_STANDARD_LOG_RECORD_ATTRS: frozenset[str] = frozenset(
    _logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()
) | frozenset({"message", "asctime"})

# structlog event_dict keys that are already represented in LogEventPayload
# fields and should NOT be duplicated into extra.
_STRUCTLOG_META_KEYS: frozenset[str] = frozenset(
    {"event", "level", "logger", "timestamp", "_record", "_from_structlog"}
)


class BeaconLogHandler(_logging.Handler):
    """A logging.Handler that forwards log records to the Beacon platform.

    Usage:
        handler = BeaconLogHandler(level=logging.WARNING)
        logging.getLogger().addHandler(handler)

    The handler is safe from recursion: if httpx or the transport emits
    log records during sending, those records are detected and skipped.
    """

    def __init__(self, level: int = _logging.WARNING) -> None:
        super().__init__(level=level)
        self._beacon_internal = False

    def emit(self, record: _logging.LogRecord) -> None:
        """Process a log record and send it to Beacon.

        No-ops if:
        - The SDK is not initialized (Hub.current() is None)
        - We are already inside an emit() call (recursion guard)
        """
        # Anti-recursion guard: if we are already inside emit(), skip.
        if self._beacon_internal:
            return

        hub = Hub.current()
        if hub is None:
            return

        self._beacon_internal = True
        try:
            self._handle_record(hub, record)
        except Exception:
            # Never let the handler crash the host application.
            # handleError is the standard logging.Handler fallback.
            self.handleError(record)
        finally:
            self._beacon_internal = False

    def _handle_record(self, hub: Hub, record: _logging.LogRecord) -> None:
        """Build a LogEventPayload from the record and send it."""
        # Detect structlog records: wrap_for_formatter sets record.msg to the
        # event_dict (a dict).  Extract "event" as the message and put the
        # remaining keys into extra so they are filterable in Beacon.
        structlog_extra: dict | None = None
        if isinstance(record.msg, dict):
            event_dict: dict = record.msg
            message = str(event_dict.get("event", ""))
            structlog_extra = {
                k: v
                for k, v in event_dict.items()
                if k not in _STRUCTLOG_META_KEYS
            }
            if not structlog_extra:
                structlog_extra = None
        else:
            message = self.format(record)

        log_extra = self._extract_extra(record)

        # Layer extras: scope (lowest) < structlog context < per-log extra (highest)
        scope = get_current_scope()
        merged: dict | None = None
        if scope is not None and scope.extras:
            merged = dict(scope.extras)
        if structlog_extra:
            merged = {**(merged or {}), **structlog_extra}
        if log_extra:
            merged = {**(merged or {}), **log_extra}

        payload = LogEventPayload(
            level=record.levelname.lower(),
            message=message,
            timestamp=int(record.created * 1000),
            service=hub.config.service,
            logger_name=record.name,
            extra=merged or None,
            # Caller info from LogRecord (zero-cost, no inspect needed)
            caller_file=record.pathname,
            caller_function=record.funcName,
            caller_line=record.lineno,
        )

        # Enrich with scope context (trace_id, HTTP)
        if scope is not None:
            payload.trace_id = scope.trace_id
            payload.http_method = scope.http_method
            payload.http_route = scope.http_route

        # Promote user_id from merged extras to dedicated field
        if merged and "user_id" in merged:
            payload.user_id = str(merged["user_id"])

        envelope = Envelope(
            url=hub.dsn.logs_url,
            payload=to_dict(payload),
        )
        hub.transport.send(envelope)

    @staticmethod
    def _extract_extra(record: _logging.LogRecord) -> dict | None:
        """Extract non-standard attributes from a LogRecord as the extra dict."""
        extra = {}
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_"):
                extra[key] = value
        return extra if extra else None


# Logger name prefixes whose debug/info output is pure noise for the
# execution timeline.  The useful information (HTTP method, URL, status,
# duration) is already captured by the httpx/requests/aiohttp integration
# as a dedicated "http" breadcrumb, so we skip these to keep the timeline
# readable.
_IGNORED_LOGGER_PREFIXES: tuple[str, ...] = (
    "httpx",
    "httpcore",
    "hpack",
    "urllib3",
)


class BreadcrumbLogHandler(_logging.Handler):
    """A logging.Handler that only captures breadcrumbs (no server sends).

    This handler runs at DEBUG level so that ALL *application* log calls
    during a request are recorded as breadcrumbs, regardless of the
    send-level threshold configured on BeaconLogHandler.

    Logs from HTTP transport libraries (httpx, httpcore, urllib3) are
    filtered out because they are noisy internal details — the useful
    HTTP information is already captured as ``category="http"``
    breadcrumbs by the integrations.
    """

    def __init__(self) -> None:
        super().__init__(level=_logging.DEBUG)
        self._beacon_internal = False

    def emit(self, record: _logging.LogRecord) -> None:
        if self._beacon_internal:
            return
        # Skip noisy library-internal loggers
        if record.name.startswith(_IGNORED_LOGGER_PREFIXES):
            return
        self._beacon_internal = True
        try:
            # Detect structlog: record.msg is a dict with "event" key
            if isinstance(record.msg, dict):
                message = str(record.msg.get("event", ""))
                data = self._build_data_structlog(record)
            else:
                message = record.getMessage()
                data = self._build_data(record)
            add_breadcrumb(
                category="log",
                message=message,
                level=record.levelname.lower(),
                data=data,
            )
        except Exception:
            self.handleError(record)
        finally:
            self._beacon_internal = False

    @staticmethod
    def _build_data(record: _logging.LogRecord) -> dict | None:
        """Build breadcrumb data from the log record's extra fields."""
        data: dict = {}
        if record.name != "root":
            data["logger"] = record.name
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_"):
                data[key] = value
        return data if data else None

    @staticmethod
    def _build_data_structlog(record: _logging.LogRecord) -> dict | None:
        """Build breadcrumb data from a structlog event_dict record."""
        data: dict = {}
        if record.name != "root":
            data["logger"] = record.name
        if isinstance(record.msg, dict):
            for k, v in record.msg.items():
                if k not in _STRUCTLOG_META_KEYS:
                    data[k] = v
        return data if data else None
