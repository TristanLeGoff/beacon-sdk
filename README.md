# Beacon Python SDK — Complete Setup Guide

A step-by-step tutorial to integrate the Beacon monitoring SDK into your Python project. By the end of this guide, your application will automatically report unhandled exceptions, forward logs, and track execution breadcrumbs to the Beacon platform.

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Installation](#installation)
3. [Getting Your DSN](#getting-your-dsn)
4. [Minimal Setup (FastAPI)](#minimal-setup-fastapi)
5. [How It Works](#how-it-works)
6. [Automatic Log Capture](#automatic-log-capture)
7. [Adding User & Request Context](#adding-user--request-context)
8. [Manual Exception Capture](#manual-exception-capture)
9. [Manual Message Capture](#manual-message-capture)
10. [Function Tracing](#function-tracing)
11. [HTTP Error Capture (4xx)](#http-error-capture-4xx)
12. [Automatic Integrations (Breadcrumbs)](#automatic-integrations-breadcrumbs)
13. [Graceful Shutdown](#graceful-shutdown)
14. [Configuration Reference](#configuration-reference)
15. [Dry-Run Mode (Testing)](#dry-run-mode-testing)
16. [Complete Example Application](#complete-example-application)
17. [Troubleshooting](#troubleshooting)

---

## Prerequisites

- **Python 3.11+**
- **FastAPI** (or any Starlette-based framework)
- A running **Beacon platform** instance (default: `http://localhost:8005`)
- **uv** as your package manager (recommended)

---

## Installation

### From the Beacon monorepo (development)

```bash
cd sdk/python
uv pip install -e ".[fastapi]"
```

### From a built wheel

```bash
uv pip install beacon-sdk[fastapi]
```

The `[fastapi]` extra pulls in `fastapi>=0.100.0` and `starlette>=0.27.0`. If you only need the core SDK (manual capture, no middleware), you can omit it:

```bash
uv pip install beacon-sdk
```

### Verify the installation

```bash
uv run python -c "import beacon_sdk; print(beacon_sdk.__version__)"
# Output: 0.1.0
```

---

## Getting Your DSN

The **DSN** (Data Source Name) is a URL that tells the SDK where to send events. It contains your project ID and API key.

**Format:**

```
http://<host>/ingest/<project_id>?key=<public_key>
```

**How to get it:**

1. Open the Beacon web UI
2. Navigate to your project's **Settings** page
3. Copy the DSN string

**Example:**

```
http://localhost:8005/ingest/550e8400-e29b-41d4-a716-446655440000?key=a1b2c3d4e5f6
```

> **Tip:** Store the DSN in an environment variable (`BEACON_DSN`) to avoid hardcoding it.

---

## Minimal Setup (FastAPI)

Here is the minimum code required to get Beacon running in a FastAPI application:

```python
import logging
import os

from contextlib import asynccontextmanager
from fastapi import FastAPI

import beacon_sdk


# 1. Initialize the SDK (before creating the app)
beacon_sdk.init(
    dsn=os.getenv("BEACON_DSN"),
    service="my-api",
)


# 2. Use a lifespan handler for graceful shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await beacon_sdk.shutdown()


app = FastAPI(lifespan=lifespan)


# 3. Add the middleware (automatic exception capture)
app.add_middleware(beacon_sdk.get_middleware())


# 4. That's it — exceptions and logs are now captured
@app.get("/")
def hello():
    return {"message": "Hello, World!"}


@app.get("/error")
def trigger_error():
    raise ValueError("Something went wrong!")  # ← captured automatically
```

**Run the app:**

```bash
BEACON_DSN="http://localhost:8005/ingest/<project_id>?key=<key>" \
  uv run uvicorn main:app --reload
```

Hit `GET /error` and the exception will appear in the Beacon dashboard within seconds, complete with:
- Exception type and message
- Full traceback with source context (5 lines before/after each frame)
- Local variables at each stack frame
- HTTP request details (method, URL, headers, body, query string)
- Request duration
- Runtime environment (Python version, OS, hostname)

---

## How It Works

When you call `beacon_sdk.init()`, three things happen:

1. **Log handler attached** — A `logging.Handler` is added to the root logger. Any log at `WARNING` or above is forwarded to Beacon asynchronously.
2. **Breadcrumb handler attached** — A second handler captures _all_ logs (including `DEBUG`) as breadcrumbs, providing execution context when an error occurs.
3. **Integrations activated** — The SDK auto-detects installed libraries (`httpx`, `requests`, `aiohttp`, `sqlalchemy`, `redis`) and instruments them to produce breadcrumbs.

When you add the middleware via `app.add_middleware(beacon_sdk.get_middleware())`:

4. **Request tracking** — Each request gets a unique `trace_id` (UUID4) and a scope that tracks `http_method` and `http_route`.
5. **Exception capture** — Unhandled exceptions are serialized with full context and queued for delivery.
6. **Async transport** — Events are buffered in an `asyncio.Queue` and flushed in batches via `httpx` (non-blocking, never impacts your app's response time).

---

## Automatic Log Capture

After `beacon_sdk.init()`, Python's standard `logging` module is instrumented. Any log at the configured level (default: `WARNING`) or above is sent to Beacon.

```python
import logging

logger = logging.getLogger(__name__)

# These are captured and sent to Beacon:
logger.warning("Disk usage is at 90%")
logger.error("Payment gateway timeout", extra={"gateway": "stripe", "timeout_ms": 5000})
logger.critical("Database connection pool exhausted")

# These are NOT captured (below WARNING) but are still recorded as breadcrumbs:
logger.info("User logged in")
logger.debug("Cache hit for key=user:123")
```

### Passing extra data

Use the `extra` parameter to attach structured metadata to logs:

```python
logger.warning(
    "Slow query detected",
    extra={
        "query": "SELECT * FROM users WHERE ...",
        "duration_ms": 1523,
        "database": "primary",
    },
)
```

These key-value pairs appear as searchable fields in the Beacon log explorer.

### Changing the capture level

To capture `INFO` and above:

```python
beacon_sdk.init(
    dsn="...",
    service="my-api",
    log_level=logging.INFO,
)
```

---

## Adding User & Request Context

Use `set_extra()` to attach contextual information to the current request scope. All logs and errors within that request will carry these fields.

```python
from fastapi import Request

import beacon_sdk


@app.middleware("http")
async def inject_user_context(request: Request, call_next):
    # After authenticating the user:
    user = await get_current_user(request)
    if user:
        beacon_sdk.set_extra({
            "user_id": str(user.id),
            "user_email": user.email,
            "account_id": str(user.account_id),
        })
    return await call_next(request)
```

Or directly inside a route handler:

```python
@app.post("/checkout")
async def checkout(request: Request):
    beacon_sdk.set_extra({
        "user_id": str(request.state.user.id),
        "cart_total": str(cart.total),
        "item_count": str(len(cart.items)),
    })

    # Any log or error from here on will include these fields
    process_order(cart)
    return {"status": "ok"}
```

> **Note:** `set_extra()` values must be strings. The `user_id` key is special — it gets promoted to a dedicated field in the Beacon UI for easier filtering.

---

## Manual Exception Capture

The middleware automatically captures unhandled exceptions. But you can also capture **handled** exceptions that you don't want to re-raise:

```python
import beacon_sdk


@app.get("/users/{user_id}")
async def get_user(user_id: int):
    try:
        user = await fetch_user_from_external_api(user_id)
    except ExternalAPIError as e:
        # Capture the error in Beacon but return a graceful response
        beacon_sdk.capture_exception(e)
        return {"error": "User service temporarily unavailable"}

    return user
```

You can also call it without arguments inside an `except` block — it uses `sys.exc_info()` automatically:

```python
try:
    do_something_risky()
except Exception:
    beacon_sdk.capture_exception()  # captures the current exception
    raise  # optionally re-raise
```

---

## Manual Message Capture

Send arbitrary messages to Beacon without raising an exception:

```python
import beacon_sdk

beacon_sdk.capture_message("Deployment completed successfully", level="info")
beacon_sdk.capture_message("Feature flag 'new-checkout' enabled for 50% of users", level="info")
beacon_sdk.capture_message("Rate limit approaching threshold", level="warning")
```

These appear in the Beacon log explorer alongside automatically captured logs.

---

## Function Tracing

The `@beacon_sdk.trace` decorator records a breadcrumb every time a function is called. This gives you visibility into the execution flow leading up to an error.

```python
import beacon_sdk


@beacon_sdk.trace
def validate_payment(amount: float, currency: str) -> bool:
    if amount <= 0:
        raise ValueError("Amount must be positive")
    return True


@beacon_sdk.trace
async def charge_customer(customer_id: str, amount: float):
    gateway_response = await payment_gateway.charge(customer_id, amount)
    if not gateway_response.success:
        raise PaymentError(gateway_response.error)
    return gateway_response


@app.post("/pay")
async def pay(request: PaymentRequest):
    validate_payment(request.amount, request.currency)         # breadcrumb recorded
    result = await charge_customer(request.customer_id, 99.99) # breadcrumb recorded
    return result
```

Each breadcrumb records:
- Function qualified name (`module.ClassName.method_name`)
- Execution duration in milliseconds
- `level="error"` if the function raised an exception

When an error occurs in `charge_customer`, the Beacon error detail page shows the full breadcrumb trail:

```
[breadcrumb] function  validate_payment       12ms   info
[breadcrumb] http      POST payment-gateway    340ms  info
[breadcrumb] function  charge_customer         355ms  error
```

---

## HTTP Error Capture (4xx)

By default, only unhandled exceptions are captured. You can also instruct the SDK to log HTTP 4xx responses:

```python
beacon_sdk.init(
    dsn="...",
    service="my-api",
    capture_http_errors=True,
    http_error_exclude={401, 403},  # don't log auth failures (default)
)
```

With this enabled, responses like `400 Bad Request`, `404 Not Found`, `422 Unprocessable Entity`, and `429 Too Many Requests` are logged to Beacon. Status codes in `http_error_exclude` are ignored (401 and 403 by default, since they represent normal auth flows).

---

## Automatic Integrations (Breadcrumbs)

When `beacon_sdk.init()` runs, it checks for installed libraries and instruments them automatically. No configuration needed.

### httpx

If `httpx` is installed, all outgoing HTTP requests (sync and async) are recorded as breadcrumbs:

```python
import httpx

# This HTTP call is automatically recorded as a breadcrumb
response = await httpx.AsyncClient().get("https://api.example.com/users")
```

Breadcrumb: `http | GET https://api.example.com/users | 200 | 145ms`

> Beacon's own HTTP calls are automatically excluded.

### requests

If `requests` is installed:

```python
import requests

response = requests.get("https://api.example.com/data")
```

Breadcrumb: `http | GET https://api.example.com/data | 200 | 230ms`

### aiohttp

If `aiohttp` is installed:

```python
import aiohttp

async with aiohttp.ClientSession() as session:
    response = await session.get("https://api.example.com/items")
```

Breadcrumb: `http | GET https://api.example.com/items | 200 | 180ms`

### SQLAlchemy

If `sqlalchemy` is installed, SQL queries are recorded:

```python
from sqlalchemy import create_engine, text

engine = create_engine("postgresql://...")
with engine.connect() as conn:
    conn.execute(text("SELECT * FROM users WHERE id = :id"), {"id": 42})
```

Breadcrumb: `function | SQL query | SELECT * FROM users WHERE id = ... | 8ms`

> Queries are truncated to 200 characters for safety.

### Redis

If `redis` is installed:

```python
import redis

r = redis.Redis()
r.get("session:abc123")
```

Breadcrumb: `function | REDIS GET | 2ms`

### Summary

| Library      | Breadcrumb Category | Captured Data                          |
|-------------|---------------------|----------------------------------------|
| `httpx`      | `http`              | method, URL, status_code, duration_ms  |
| `requests`   | `http`              | method, URL, status_code, duration_ms  |
| `aiohttp`    | `http`              | method, URL, status_code, duration_ms  |
| `sqlalchemy` | `function`          | query text (truncated), duration_ms    |
| `redis`      | `function`          | command name, duration_ms              |

All integrations are torn down cleanly when `beacon_sdk.shutdown()` is called.

---

## Graceful Shutdown

Always call `shutdown()` when your application stops. This flushes any buffered events and closes the HTTP connection pool.

### Using FastAPI's lifespan (recommended)

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

import beacon_sdk


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await beacon_sdk.shutdown()


app = FastAPI(lifespan=lifespan)
```

### Using the deprecated `on_event` API

```python
@app.on_event("shutdown")
async def on_shutdown():
    await beacon_sdk.shutdown()
```

If `shutdown()` is not called, events still in the buffer will be lost when the process exits.

---

## Configuration Reference

All configuration is passed to `beacon_sdk.init()`:

```python
import logging

import beacon_sdk

beacon_sdk.init(
    # Required
    dsn="http://localhost:8005/ingest/<project_id>?key=<public_key>",

    # Optional
    service="my-api",              # Service name (appears in Beacon UI)
    log_level=logging.WARNING,     # Minimum log level to capture (default: WARNING)
    max_queue_size=1000,           # Max buffered events before dropping (default: 1000)
    batch_size=50,                 # Events sent per flush batch (default: 50)
    flush_interval=5.0,            # Seconds between flush cycles (default: 5.0)
    capture_http_errors=False,     # Log 4xx HTTP responses (default: False)
    http_error_exclude={401, 403}, # 4xx codes to ignore (default: {401, 403})
)
```

### Parameter details

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `dsn` | `str \| None` | _required_ | Beacon DSN URL. Pass `None` or `""` for dry-run mode. |
| `service` | `str \| None` | `None` | Service name tag attached to all events. |
| `log_level` | `int` | `logging.WARNING` | Minimum Python log level to forward. Use `logging.INFO`, `logging.DEBUG`, etc. |
| `max_queue_size` | `int` | `1000` | Maximum events in the async buffer. New events are silently dropped when full. |
| `batch_size` | `int` | `50` | Number of events drained per flush cycle. |
| `flush_interval` | `float` | `5.0` | Seconds between background flush cycles. |
| `capture_http_errors` | `bool` | `False` | Whether to log 4xx HTTP responses as log events. |
| `http_error_exclude` | `set[int]` | `{401, 403}` | HTTP status codes to skip when `capture_http_errors` is enabled. |

---

## Dry-Run Mode (Testing)

Pass `dsn=None` or `dsn=""` to disable all SDK operations. Every function becomes a no-op — no events are buffered, no HTTP calls are made, no log handlers are attached.

```python
import os

import beacon_sdk

beacon_sdk.init(
    dsn=os.getenv("BEACON_DSN"),  # None in test environments
    service="my-api",
)
```

This is safe to use in unit tests, CI pipelines, and local development without a running Beacon instance.

---

## Complete Example Application

Here is a full working example that demonstrates all SDK features:

```python
"""main.py — Example FastAPI app with full Beacon SDK integration."""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

import beacon_sdk

# ──────────────────────────────────────────────
# 1. Initialize the SDK
# ──────────────────────────────────────────────
beacon_sdk.init(
    dsn=os.getenv("BEACON_DSN"),
    service="example-api",
    log_level=logging.INFO,           # capture INFO and above
    capture_http_errors=True,         # log 4xx responses
    http_error_exclude={401, 403},    # except auth failures
)

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# 2. App setup with lifespan
# ──────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Application starting up")
    yield
    await beacon_sdk.shutdown()


app = FastAPI(title="Example API", lifespan=lifespan)
app.add_middleware(beacon_sdk.get_middleware())


# ──────────────────────────────────────────────
# 3. User context middleware
# ──────────────────────────────────────────────
USERS_DB = {
    1: {"id": 1, "name": "Alice", "email": "alice@example.com", "verified": True},
    2: {"id": 2, "name": "Bob", "email": "bob@example.com", "verified": False},
}


@app.middleware("http")
async def attach_user_context(request: Request, call_next):
    user_id = request.headers.get("X-User-Id")
    if user_id and user_id.isdigit():
        user = USERS_DB.get(int(user_id))
        if user:
            beacon_sdk.set_extra({
                "user_id": str(user["id"]),
                "user_email": user["email"],
            })
    return await call_next(request)


# ──────────────────────────────────────────────
# 4. Traced helper functions
# ──────────────────────────────────────────────
@beacon_sdk.trace
def verify_user(user_id: int) -> dict:
    """Look up and verify a user. Traced for breadcrumbs."""
    user = USERS_DB.get(user_id)
    if not user:
        raise LookupError(f"User {user_id} not found")
    if not user["verified"]:
        raise PermissionError(f"User {user_id} is not verified")
    return user


# ──────────────────────────────────────────────
# 5. Routes
# ──────────────────────────────────────────────
@app.get("/users/{user_id}")
def get_user(user_id: int):
    """Demonstrates automatic exception capture."""
    user = verify_user(user_id)  # raises if not found → captured by middleware
    return user


class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/login")
def login(body: LoginRequest):
    """Demonstrates log capture with extras."""
    user = next((u for u in USERS_DB.values() if u["name"] == body.username), None)
    if not user:
        logger.warning("Failed login attempt", extra={"username": body.username})
        raise HTTPException(status_code=401, detail="Invalid credentials")

    logger.info(
        "User logged in",
        extra={"user_id": user["id"], "username": user["name"]},
    )
    return {"message": f"Welcome, {user['name']}!"}


@app.get("/safe-error")
def safe_error():
    """Demonstrates manual exception capture (handled error)."""
    try:
        result = 1 / 0
    except ZeroDivisionError as e:
        beacon_sdk.capture_exception(e)
        return {"error": "Something went wrong, but we handled it."}

    return {"result": result}


@app.get("/message")
def send_message():
    """Demonstrates manual message capture."""
    beacon_sdk.capture_message("Manual health check triggered", level="info")
    return {"status": "ok"}
```

**Run it:**

```bash
BEACON_DSN="http://localhost:8005/ingest/<project_id>?key=<key>" \
  uv run uvicorn main:app --reload --port 8001
```

**Test it:**

```bash
# Trigger an unhandled exception (user not found)
curl http://localhost:8001/users/999

# Trigger a handled exception
curl http://localhost:8001/safe-error

# Trigger a log with extras
curl -X POST http://localhost:8001/login \
  -H "Content-Type: application/json" \
  -d '{"username": "unknown", "password": "test"}'

# Send a manual message
curl http://localhost:8001/message

# With user context
curl -H "X-User-Id: 1" http://localhost:8001/users/1
```

Open the Beacon dashboard to see your errors, logs, and breadcrumbs.

---

## Troubleshooting

### No events appearing in Beacon

1. **Check the DSN** — Make sure the URL, project ID, and key are correct.
2. **Check the Beacon server** — Is it running at the host specified in the DSN?
3. **Check the middleware** — Did you call `app.add_middleware(beacon_sdk.get_middleware())`?
4. **Check log level** — The default is `WARNING`. If you're logging at `INFO`, set `log_level=logging.INFO`.
5. **Check for dry-run mode** — If `BEACON_DSN` is not set, the SDK is in dry-run mode (no-ops).

### Events are being dropped

The SDK warns once to stderr when events are dropped. Common causes:

- **Buffer full** — Increase `max_queue_size` or decrease `flush_interval` for faster flushes.
- **Beacon unreachable** — Check network connectivity. The SDK drops events silently after one warning.

### SDK errors crashing my app

This should never happen. The SDK is designed to fail silently. If you encounter this, please file a bug.

### Breadcrumbs not showing up

- Breadcrumbs are only attached to **error events**, not to individual logs.
- Make sure the integration's library is installed _before_ calling `beacon_sdk.init()`.
- The `@beacon_sdk.trace` decorator only records breadcrumbs inside a request context (i.e., when the middleware is active).

### Duplicate log entries

If you see duplicate logs, you may have called `beacon_sdk.init()` more than once, or added multiple handlers to the root logger manually. The SDK attaches its handler once — avoid re-initializing.
