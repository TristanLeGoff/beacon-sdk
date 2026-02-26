"""Request-scoped context via contextvars: trace_id, extras, HTTP info."""

from __future__ import annotations

import contextvars
import dataclasses


@dataclasses.dataclass(slots=True)
class Scope:
    """Holds per-request context for log enrichment."""

    trace_id: str  # UUID4 hex (32 chars)
    http_method: str | None = None
    http_route: str | None = None
    extras: dict[str, str] = dataclasses.field(default_factory=dict)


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


def set_extra(data: dict[str, str]) -> None:
    """Merge arbitrary key-value pairs into the current scope's extras.

    These extras are attached to every log in the current request scope.
    If a key already exists, it is overwritten.
    No-op if no scope is active (i.e. outside a request).

    Args:
        data: Key-value pairs to merge into the scope extras.
    """
    scope = _scope_var.get()
    if scope is not None:
        scope.extras.update(data)
