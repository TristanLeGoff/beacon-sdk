"""Request-scoped context via contextvars: trace_id, user, HTTP info."""

from __future__ import annotations

import contextvars
import dataclasses


@dataclasses.dataclass(slots=True)
class Scope:
    """Holds per-request context for log enrichment."""

    trace_id: str  # UUID4 hex (32 chars)
    user: dict | None = None  # {"id": ..., "username": ..., "email": ...}
    http_method: str | None = None
    http_route: str | None = None
    tags: dict[str, str] = dataclasses.field(default_factory=dict)


_scope_var: contextvars.ContextVar[Scope | None] = contextvars.ContextVar(
    "beacon_scope", default=None
)


def push_scope(scope: Scope) -> contextvars.Token:
    """Set a new scope. Returns a token for reset."""
    return _scope_var.set(scope)


def get_current_scope() -> Scope | None:
    """Return the current scope, or None if outside a request."""
    return _scope_var.get()


def pop_scope(token: contextvars.Token) -> None:
    """Reset the scope using the token from push_scope."""
    _scope_var.reset(token)


def set_user(user_id: str) -> None:
    """Set user ID on the current scope.

    No-op if no scope is active (i.e. outside a request).

    Args:
        user_id: The user identifier to attach to logs/errors.
    """
    scope = _scope_var.get()
    if scope is not None:
        scope.user = {"id": user_id}


def set_tag(key: str, value: str) -> None:
    """Set a tag on the current scope.

    Tags are merged into the log event's extra dict at emit time.
    No-op if no scope is active.

    Args:
        key: Tag name.
        value: Tag value.
    """
    scope = _scope_var.get()
    if scope is not None:
        scope.tags[key] = value
