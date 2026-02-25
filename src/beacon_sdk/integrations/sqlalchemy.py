"""SQLAlchemy instrumentation via engine event listeners."""

from __future__ import annotations

import time

try:
    from sqlalchemy import Engine, event
except ImportError:
    Engine = None

from beacon_sdk.breadcrumbs import add_breadcrumb

_QUERY_MAX_LENGTH = 200


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    """Store the start time before query execution."""
    conn.info["_beacon_query_start"] = time.perf_counter()


def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    """Record a breadcrumb after query execution."""
    start = conn.info.pop("_beacon_query_start", None)
    if start is not None:
        duration_ms = int((time.perf_counter() - start) * 1000)
        add_breadcrumb(
            category="function",
            message="SQL query",
            level="info",
            data={
                "query": statement[:_QUERY_MAX_LENGTH],
                "duration_ms": duration_ms,
            },
        )


def setup():
    """Install SQLAlchemy event listeners on the Engine class."""
    if Engine is None:
        return None

    # Guard against double-registration
    if event.contains(Engine, "before_cursor_execute", _before_cursor_execute):
        return None

    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(Engine, "after_cursor_execute", _after_cursor_execute)

    def teardown():
        event.remove(Engine, "before_cursor_execute", _before_cursor_execute)
        event.remove(Engine, "after_cursor_execute", _after_cursor_execute)

    return teardown
