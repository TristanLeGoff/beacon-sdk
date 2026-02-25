"""aiohttp instrumentation via TraceConfig injection."""

from __future__ import annotations

import time

try:
    import aiohttp
    from aiohttp import TraceConfig, TraceRequestEndParams
except ImportError:
    aiohttp = None

from beacon_sdk.breadcrumbs import add_breadcrumb

_original_init = None


def _create_trace_config() -> TraceConfig:
    """Create a TraceConfig that records HTTP breadcrumbs."""
    trace_config = TraceConfig()

    async def on_request_start(session, trace_config_ctx, params):
        trace_config_ctx.start = time.perf_counter()

    async def on_request_end(
        session, trace_config_ctx, params: TraceRequestEndParams
    ):
        start = getattr(trace_config_ctx, "start", None)
        if start is not None:
            duration_ms = int((time.perf_counter() - start) * 1000)
            method = params.method
            url = str(params.url)
            status_code = params.response.status
            add_breadcrumb(
                category="http",
                message=f"{method} {url}",
                level="error" if status_code >= 500 else "info",
                data={
                    "method": method,
                    "url": url,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )

    trace_config.on_request_start.append(on_request_start)
    trace_config.on_request_end.append(on_request_end)
    return trace_config


def setup():
    """Install aiohttp instrumentation by monkey-patching ClientSession.__init__."""
    global _original_init

    if aiohttp is None:
        return None

    # Guard against double-patching
    if _original_init is not None:
        return None

    _original_init = aiohttp.ClientSession.__init__

    def _patched_init(self, *args, **kwargs):
        # Inject our trace config alongside any user-provided ones
        existing = list(kwargs.get("trace_configs", []))
        existing.append(_create_trace_config())
        kwargs["trace_configs"] = existing
        _original_init(self, *args, **kwargs)

    aiohttp.ClientSession.__init__ = _patched_init

    def teardown():
        global _original_init
        aiohttp.ClientSession.__init__ = _original_init
        _original_init = None

    return teardown
