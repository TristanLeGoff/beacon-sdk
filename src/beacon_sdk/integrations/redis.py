"""Redis instrumentation via execute_command() monkey-patch."""

from __future__ import annotations

import time

try:
    import redis as redis_lib
except ImportError:
    redis_lib = None

from beacon_sdk.breadcrumbs import add_breadcrumb

_original_execute_command = None


def setup():
    """Install Redis instrumentation by monkey-patching Redis.execute_command()."""
    global _original_execute_command

    if redis_lib is None:
        return None

    # Guard against double-patching
    if _original_execute_command is not None:
        return None

    _original_execute_command = redis_lib.Redis.execute_command

    def _patched_execute_command(self, *args, **kwargs):
        command = args[0] if args else "UNKNOWN"
        start = time.perf_counter()
        result = _original_execute_command(self, *args, **kwargs)
        duration_ms = int((time.perf_counter() - start) * 1000)
        add_breadcrumb(
            category="function",
            message=f"REDIS {command}",
            level="info",
            data={
                "command": command,
                "duration_ms": duration_ms,
            },
        )
        return result

    redis_lib.Redis.execute_command = _patched_execute_command

    def teardown():
        global _original_execute_command
        redis_lib.Redis.execute_command = _original_execute_command
        _original_execute_command = None

    return teardown
