"""httpx instrumentation via monkey-patching __init__ to inject event hooks."""

from __future__ import annotations

import time

import httpx

from beacon_sdk.breadcrumbs import add_breadcrumb

_original_client_init = None
_original_async_client_init = None


def _is_beacon_url(url: str) -> bool:
    """Check if the URL is a Beacon ingestion URL (skip instrumenting our own calls)."""
    from beacon_sdk.hub import Hub

    hub = Hub.current()
    if hub is None:
        return False
    return url.startswith(hub.dsn.base_url)


def _make_request_hook(original_hook=None):
    """Create a sync request event hook that stores the start time."""

    def on_request(request: httpx.Request) -> None:
        request.extensions["_beacon_start"] = time.perf_counter()
        if original_hook is not None:
            original_hook(request)

    return on_request


def _make_response_hook(original_hook=None):
    """Create a sync response event hook that records the breadcrumb."""

    def on_response(response: httpx.Response) -> None:
        start = response.request.extensions.get("_beacon_start")
        if start is not None and not _is_beacon_url(str(response.request.url)):
            duration_ms = int((time.perf_counter() - start) * 1000)
            method = response.request.method
            url = str(response.request.url)
            add_breadcrumb(
                category="http",
                message=f"{method} {url}",
                level="error" if response.status_code >= 500 else "info",
                data={
                    "method": method,
                    "url": url,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
        if original_hook is not None:
            original_hook(response)

    return on_response


def _make_async_request_hook(original_hook=None):
    """Create an async request event hook that stores the start time."""

    async def on_request(request: httpx.Request) -> None:
        request.extensions["_beacon_start"] = time.perf_counter()
        if original_hook is not None:
            await original_hook(request)

    return on_request


def _make_async_response_hook(original_hook=None):
    """Create an async response event hook that records the breadcrumb."""

    async def on_response(response: httpx.Response) -> None:
        start = response.request.extensions.get("_beacon_start")
        if start is not None and not _is_beacon_url(str(response.request.url)):
            duration_ms = int((time.perf_counter() - start) * 1000)
            method = response.request.method
            url = str(response.request.url)
            add_breadcrumb(
                category="http",
                message=f"{method} {url}",
                level="error" if response.status_code >= 500 else "info",
                data={
                    "method": method,
                    "url": url,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
        if original_hook is not None:
            await original_hook(response)

    return on_response


def _patched_client_init(self, *args, **kwargs):
    """Wrapped Client.__init__ that injects event hooks."""
    _original_client_init(self, *args, **kwargs)
    # Inject our hooks while preserving any existing user hooks
    existing_request_hooks = list(self.event_hooks.get("request", []))
    existing_response_hooks = list(self.event_hooks.get("response", []))
    self.event_hooks["request"] = [_make_request_hook()] + existing_request_hooks
    self.event_hooks["response"] = existing_response_hooks + [_make_response_hook()]


def _patched_async_client_init(self, *args, **kwargs):
    """Wrapped AsyncClient.__init__ that injects async event hooks."""
    _original_async_client_init(self, *args, **kwargs)
    # Inject our hooks while preserving any existing user hooks
    existing_request_hooks = list(self.event_hooks.get("request", []))
    existing_response_hooks = list(self.event_hooks.get("response", []))
    hooks = [_make_async_request_hook()] + existing_request_hooks
    self.event_hooks["request"] = hooks
    resp_hooks = existing_response_hooks + [_make_async_response_hook()]
    self.event_hooks["response"] = resp_hooks


def setup():
    """Install httpx event hooks by monkey-patching Client and AsyncClient __init__."""
    global _original_client_init, _original_async_client_init

    # Guard against double-patching (idempotent)
    if _original_client_init is not None:
        return None

    _original_client_init = httpx.Client.__init__
    _original_async_client_init = httpx.AsyncClient.__init__

    httpx.Client.__init__ = _patched_client_init
    httpx.AsyncClient.__init__ = _patched_async_client_init

    def teardown():
        global _original_client_init, _original_async_client_init
        httpx.Client.__init__ = _original_client_init
        httpx.AsyncClient.__init__ = _original_async_client_init
        _original_client_init = None
        _original_async_client_init = None

    return teardown
