"""Serialization helpers for exception, request, and environment data."""

from __future__ import annotations

import platform
import socket
import time
import types
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.requests import Request

from beacon_sdk.types import (
    EnvironmentData,
    RequestData,
    StackFrame,
)

# Headers that must be redacted to avoid leaking credentials
_SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "x-api-key", "x-beacon-key"})

# Maximum request body size to capture (bytes)
_MAX_BODY_SIZE = 10 * 1024  # 10 KB


_MAX_LOCAL_VALUE_LEN = 200
_MAX_LOCALS_PER_FRAME = 20
_SKIP_LOCAL_TYPES = (type, types.FunctionType, types.ModuleType)

# Path fragments that indicate a frame is NOT user application code
_NON_APP_MARKERS = (
    "site-packages",
    "dist-packages",
    "lib/python",
    "Lib\\site-packages",
    "\\lib\\python",
    "/lib/python",
    "beacon_sdk",
)


_CONTEXT_LINES = 5  # Lines before and after the error line


def _read_source_context(
    filename: str, lineno: int
) -> tuple[str | None, list[str] | None, list[str] | None]:
    """Read source context around the given line number.

    Returns:
        (context_line, pre_context, post_context) or (None, None, None) on failure.
    """
    try:
        import linecache

        lines = linecache.getlines(filename)
        if not lines or lineno < 1 or lineno > len(lines):
            return None, None, None

        idx = lineno - 1
        context_line = lines[idx].rstrip("\n\r")

        start = max(0, idx - _CONTEXT_LINES)
        end = idx + 1 + _CONTEXT_LINES
        pre = [ln.rstrip("\n\r") for ln in lines[start:idx]]
        post = [ln.rstrip("\n\r") for ln in lines[idx + 1 : end]]

        return (
            context_line,
            pre if pre else None,
            post if post else None,
        )
    except Exception:
        return None, None, None


def _safe_repr(value: object) -> str:
    """Return a JSON-safe string representation of a value."""
    try:
        r = repr(value)
    except Exception:
        return "<unrepresentable>"
    if len(r) > _MAX_LOCAL_VALUE_LEN:
        return r[: _MAX_LOCAL_VALUE_LEN - 3] + "..."
    return r


def _extract_locals(frame) -> dict[str, str] | None:
    """Extract local variables from a traceback frame object.

    Filters out modules, functions, classes, and dunder names.
    Returns None if no locals worth showing.
    """
    if frame is None:
        return None
    raw = frame.f_locals
    if not raw:
        return None
    result: dict[str, str] = {}
    for key, value in raw.items():
        if key.startswith("__") and key.endswith("__"):
            continue
        if isinstance(value, _SKIP_LOCAL_TYPES):
            continue
        # Skip modules
        if hasattr(value, "__module__") and hasattr(value, "__file__"):
            continue
        result[key] = _safe_repr(value)
        if len(result) >= _MAX_LOCALS_PER_FRAME:
            break
    return result if result else None


def serialize_exception(
    exc: BaseException,
) -> tuple[str, str, list[StackFrame]]:
    """Serialize an exception into (type, value, frames).

    Returns:
        A tuple of (exception_type, exception_value, traceback_frames).
        exception_type is the class name (e.g. "ValueError").
        exception_value is str(exc), truncated to 2048 chars.
        traceback_frames is a list of StackFrame from walking the traceback.
    """
    exception_type = type(exc).__name__
    exception_value = str(exc)[:2048]

    frames: list[StackFrame] = []
    tb = exc.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        filename = frame.f_code.co_filename
        in_app = not any(marker in filename for marker in _NON_APP_MARKERS)
        context_line = None
        pre_context = None
        post_context = None
        if in_app:
            context_line, pre_context, post_context = _read_source_context(
                filename, tb.tb_lineno
            )
        frames.append(
            StackFrame(
                file=filename,
                line=tb.tb_lineno,
                function=frame.f_code.co_name,
                locals=_extract_locals(frame) if in_app else None,
                in_app=in_app,
                context_line=context_line,
                pre_context=pre_context,
                post_context=post_context,
            )
        )
        tb = tb.tb_next

    return exception_type, exception_value, frames


async def serialize_request(
    request: Request,
    *,
    cached_body: bytes | None = None,
    duration_ms: int | None = None,
) -> RequestData:
    """Serialize a Starlette request into RequestData.

    Sanitizes sensitive headers (Authorization, Cookie, etc.).
    Limits body capture to _MAX_BODY_SIZE bytes.

    Args:
        request: The Starlette request.
        cached_body: Pre-read body bytes (needed because BaseHTTPMiddleware
                     consumes the body stream before _capture runs).
    """
    # 1. Sanitize headers
    headers: dict[str, str] = {}
    for key, value in request.headers.items():
        if key.lower() in _SENSITIVE_HEADERS:
            headers[key] = "[Filtered]"
        else:
            headers[key] = value

    # 2. Capture query string
    query_string = str(request.url.query) if request.url.query else None

    # 3. Capture body with size limit
    body: str | None = None
    raw_body = cached_body
    if raw_body is None:
        try:
            raw_body = await request.body()
        except Exception:
            raw_body = None
    if raw_body and len(raw_body) <= _MAX_BODY_SIZE:
        body = raw_body.decode("utf-8", errors="replace")

    # 4. Extract the route pattern from FastAPI/Starlette scope
    route_path: str | None = None
    if "route" in request.scope:
        route_obj = request.scope["route"]
        route_path = getattr(route_obj, "path", None)

    return RequestData(
        method=request.method,
        url=str(request.url),
        route=route_path,
        headers=headers,
        query_string=query_string,
        body=body,
        duration_ms=duration_ms,
    )


def serialize_request_sync(
    request: Request,
    *,
    cached_body: bytes | None = None,
    duration_ms: int | None = None,
) -> RequestData:
    """Synchronous version of serialize_request.

    Used by capture_exception() when called from an async context where
    run_until_complete is not available. Uses cached_body only (no await).
    """
    headers: dict[str, str] = {}
    for key, value in request.headers.items():
        if key.lower() in _SENSITIVE_HEADERS:
            headers[key] = "[Filtered]"
        else:
            headers[key] = value

    query_string = str(request.url.query) if request.url.query else None

    body: str | None = None
    if cached_body and len(cached_body) <= _MAX_BODY_SIZE:
        body = cached_body.decode("utf-8", errors="replace")

    route_path: str | None = None
    if "route" in request.scope:
        route_obj = request.scope["route"]
        route_path = getattr(route_obj, "path", None)

    return RequestData(
        method=request.method,
        url=str(request.url),
        route=route_path,
        headers=headers,
        query_string=query_string,
        body=body,
        duration_ms=duration_ms,
    )


def serialize_environment() -> EnvironmentData:
    """Capture runtime environment information."""
    return EnvironmentData(
        python_version=platform.python_version(),
        os=platform.system(),
        hostname=socket.gethostname(),
    )


def make_timestamp() -> int:
    """Return the current UTC timestamp in milliseconds."""
    return int(time.time() * 1000)
