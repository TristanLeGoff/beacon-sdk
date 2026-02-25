"""Request-scoped breadcrumb collector and request context using contextvars."""

from __future__ import annotations

import contextvars
import dataclasses
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.requests import Request

from beacon_sdk.types import Breadcrumb

_MAX_BREADCRUMBS = 100

_breadcrumbs_var: contextvars.ContextVar[list[Breadcrumb]] = contextvars.ContextVar(
    "beacon_breadcrumbs"
)


# ---------------------------------------------------------------------------
# Request context (set by middleware, read by capture_exception)
# ---------------------------------------------------------------------------


@dataclasses.dataclass(slots=True)
class RequestContext:
    """Holds the current request state during middleware dispatch."""

    request: Request
    cached_body: bytes | None
    start_time: float


_request_ctx_var: contextvars.ContextVar[RequestContext | None] = contextvars.ContextVar(
    "beacon_request_ctx", default=None
)


def set_request_context(ctx: RequestContext) -> contextvars.Token:
    """Store the current request context. Returns a token for reset."""
    return _request_ctx_var.set(ctx)


def get_request_context() -> RequestContext | None:
    """Return the current request context, or None if outside a request."""
    return _request_ctx_var.get()


def clear_request_context(token: contextvars.Token) -> None:
    """Reset the request context using the token from set_request_context."""
    _request_ctx_var.reset(token)


def start_request_breadcrumbs() -> contextvars.Token:
    """Initialize an empty breadcrumb list for the current context."""
    return _breadcrumbs_var.set([])


def add_breadcrumb(
    category: str,
    message: str,
    *,
    level: str = "info",
    data: dict | None = None,
) -> None:
    """Append a breadcrumb to the current context's list.

    No-op if no active context (i.e. outside a request).
    Drops oldest breadcrumbs when exceeding _MAX_BREADCRUMBS.
    """
    try:
        crumbs = _breadcrumbs_var.get()
    except LookupError:
        return

    crumb = Breadcrumb(
        timestamp=int(time.time() * 1000),
        category=category,
        message=message,
        level=level,
        data=data,
    )
    crumbs.append(crumb)

    if len(crumbs) > _MAX_BREADCRUMBS:
        del crumbs[: len(crumbs) - _MAX_BREADCRUMBS]


def get_breadcrumbs() -> list[Breadcrumb]:
    """Return the current context's breadcrumb list, or empty list if none."""
    try:
        return _breadcrumbs_var.get()
    except LookupError:
        return []


def clear_breadcrumbs(token: contextvars.Token) -> None:
    """Reset the context var using the token from start_request_breadcrumbs."""
    _breadcrumbs_var.reset(token)
