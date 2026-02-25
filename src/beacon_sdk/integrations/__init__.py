"""Auto-detected integrations for HTTP, DB, and cache libraries."""

from __future__ import annotations

_active_teardowns: list = []


def setup_integrations() -> None:
    """Detect installed libraries and install hooks. Called by init()."""
    _active_teardowns.clear()

    # Each integration module exposes setup() -> teardown_fn | None
    _try_setup("beacon_sdk.integrations.httpx")
    _try_setup("beacon_sdk.integrations.requests")
    _try_setup("beacon_sdk.integrations.aiohttp")
    _try_setup("beacon_sdk.integrations.sqlalchemy")
    _try_setup("beacon_sdk.integrations.redis")


def teardown_integrations() -> None:
    """Undo all monkey-patches. Called by shutdown()."""
    for fn in reversed(_active_teardowns):
        try:
            fn()
        except Exception:
            pass
    _active_teardowns.clear()


def _try_setup(module_path: str) -> None:
    """Import an integration module and call its setup().

    Skip if the library is not installed.
    """
    try:
        import importlib

        mod = importlib.import_module(module_path)
        teardown = mod.setup()
        if teardown is not None:
            _active_teardowns.append(teardown)
    except ImportError:
        pass
    except Exception:
        pass
