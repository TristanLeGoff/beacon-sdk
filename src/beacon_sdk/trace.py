"""Function tracing decorator."""

from __future__ import annotations

import asyncio
import functools
import time
from collections.abc import Callable
from typing import Any, TypeVar

from beacon_sdk.breadcrumbs import add_breadcrumb

F = TypeVar("F", bound=Callable[..., Any])


def trace(fn: F) -> F:
    """Decorator that records a 'function' breadcrumb on each call.

    Records function name, execution duration, and error status.
    Works with both sync and async functions.

    Usage:
        @beacon_sdk.trace
        def process_payment(amount, currency):
            ...
    """
    if asyncio.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                result = await fn(*args, **kwargs)
                _record(fn, start)
                return result
            except Exception:
                _record(fn, start, failed=True)
                raise

        return async_wrapper  # type: ignore[return-value]
    else:

        @functools.wraps(fn)
        def sync_wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                result = fn(*args, **kwargs)
                _record(fn, start)
                return result
            except Exception:
                _record(fn, start, failed=True)
                raise

        return sync_wrapper  # type: ignore[return-value]


def _record(fn: Callable, start: float, *, failed: bool = False) -> None:
    duration_ms = int((time.perf_counter() - start) * 1000)
    data: dict[str, Any] = {"duration_ms": duration_ms}
    if failed:
        data["status"] = "error"
    add_breadcrumb(
        category="function",
        message=fn.__qualname__,
        level="error" if failed else "info",
        data=data,
    )
