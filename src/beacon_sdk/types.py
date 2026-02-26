"""Shared dataclasses matching the Beacon platform ingestion API schemas."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(slots=True)
class Breadcrumb:
    """A single breadcrumb in the execution timeline."""

    timestamp: int
    category: str
    message: str
    level: str = "info"
    data: dict | None = None


@dataclasses.dataclass(slots=True)
class StackFrame:
    """A single frame in a traceback."""

    file: str
    line: int
    function: str
    locals: dict | None = None
    in_app: bool = True
    context_line: str | None = None
    pre_context: list[str] | None = None
    post_context: list[str] | None = None


@dataclasses.dataclass(slots=True)
class RequestData:
    """HTTP request context at the time of the error."""

    method: str
    url: str
    route: str | None = None
    headers: dict[str, str] | None = None
    query_string: str | None = None
    body: str | None = None
    duration_ms: int | None = None


@dataclasses.dataclass(slots=True)
class EnvironmentData:
    """Runtime environment information."""

    python_version: str | None = None
    os: str | None = None
    hostname: str | None = None


@dataclasses.dataclass(slots=True)
class ErrorEventPayload:
    """Error event payload sent to POST /ingest/errors."""

    exception_type: str
    exception_value: str
    traceback: list[StackFrame]
    timestamp: int
    request_data: RequestData | None = None
    environment: EnvironmentData | None = None
    breadcrumbs: list[Breadcrumb] | None = None
    service: str | None = None
    level: str = "error"


@dataclasses.dataclass(slots=True)
class LogEventPayload:
    """Log event payload sent to POST /ingest/logs."""

    level: str
    message: str
    timestamp: int
    service: str | None = None
    logger_name: str | None = None
    extra: dict | None = None
    # Structured context fields
    trace_id: str | None = None
    user_id: str | None = None
    user_data: dict | None = None
    caller_file: str | None = None
    caller_function: str | None = None
    caller_line: int | None = None
    http_method: str | None = None
    http_route: str | None = None


def to_dict(payload: ErrorEventPayload | LogEventPayload) -> dict:
    """Convert a payload dataclass to a JSON-serializable dict.

    Filters out top-level keys with None values since the platform's
    Pydantic schemas accept missing optional fields.
    """
    return {k: v for k, v in dataclasses.asdict(payload).items() if v is not None}
