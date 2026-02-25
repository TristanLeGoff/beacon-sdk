"""requests library instrumentation via Session.send() monkey-patch."""

from __future__ import annotations

import time

try:
    import requests
except ImportError:
    requests = None

from beacon_sdk.breadcrumbs import add_breadcrumb

_original_send = None


def setup():
    """Install requests instrumentation by monkey-patching Session.send()."""
    global _original_send

    if requests is None:
        return None

    # Guard against double-patching
    if _original_send is not None:
        return None

    _original_send = requests.Session.send

    def _patched_send(self, prepared_request, **kwargs):
        start = time.perf_counter()
        response = _original_send(self, prepared_request, **kwargs)
        duration_ms = int((time.perf_counter() - start) * 1000)
        add_breadcrumb(
            category="http",
            message=f"{prepared_request.method} {prepared_request.url}",
            level="error" if response.status_code >= 500 else "info",
            data={
                "method": prepared_request.method,
                "url": prepared_request.url,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    requests.Session.send = _patched_send

    def teardown():
        global _original_send
        requests.Session.send = _original_send
        _original_send = None

    return teardown
