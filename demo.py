from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import beacon_sdk
import httpx
import logging
import json
import asyncio
import random
import os


class DivideRequest(BaseModel):
    number: float


class OrderRequest(BaseModel):
    user_id: int | None = None
    product_id: int
    quantity: int = 1
    coupon_code: str | None = None
    shipping_address: dict | None = None

class LoginRequest(BaseModel):
    username: str
    password: str


app = FastAPI()

beacon_sdk.init(
    dsn="http://localhost:8005/ingest/f2c14a19-a8c6-4400-be87-7ef1426ef27b?key=f5068bac36653ae8104f67590def2574",
    service="demo-app",
    capture_http_errors=True,
)
app.add_middleware(beacon_sdk.get_middleware())


# --- Simple auth system ---

AUTH_USERS = {
    "alice": {"id": 1, "username": "alice", "email": "alice@example.com", "password": "password123"},
    "bob": {"id": 2, "username": "bob", "email": "bob@example.com", "password": "secret456"},
}

# In-memory token store (token -> user dict)
TOKENS: dict[str, dict] = {}


@app.post("/login")
async def login(body: LoginRequest):
    user = AUTH_USERS.get(body.username)
    if not user or user["password"] != body.password:
        logging.warning("Failed login attempt", extra={"username": body.username})
        raise HTTPException(status_code=401, detail="Invalid credentials")

    import uuid
    token = uuid.uuid4().hex
    TOKENS[token] = {"id": user["id"], "username": user["username"], "email": user["email"]}
    logging.info("User logged in", extra={"user_id": user["id"], "username": user["username"]})
    return {"token": token, "user": user["username"]}


def get_current_user(request) -> dict:
    """Extract and validate token from Authorization header."""
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = auth[7:]
    user = TOKENS.get(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


@app.get("/profile")
async def profile(request: Request):
    user = get_current_user(request)

    # Link this request's logs to the authenticated user and project
    beacon_sdk.set_extra({"user_id": str(user["id"]), "project_id": "demo-project"})

    logging.info("User accessed profile")
    logging.debug("Profile data loaded", extra={"email": user["email"]})
    return {"user_id": user["id"], "username": user["username"], "email": user["email"]}


@app.get("/protected/data")
async def protected_data(request: Request):
    user = get_current_user(request)

    beacon_sdk.set_extra({"user_id": str(user["id"]), "project_id": "demo-project"})

    logging.info("Fetching protected data")
    logging.warning("Sensitive data accessed", extra={"resource": "financial_report"})
    return {"data": [1, 2, 3], "user": user["username"]}


@app.get("/ok")
async def ok():
    return {"status": "ok"}


@app.get("/users/{user_id}")
async def get_user(user_id: int):
    users = {1: "Alice", 2: "Bob"}
    logging.debug("get user debug")
    logging.info("get user info")
    logging.warning("get user warning")
    logging.error("get user error")
    if user_id not in users:
        try:
            raise LookupError(f"User {user_id} not found")
        except LookupError as e:
            beacon_sdk.capture_exception(e)
        raise HTTPException(status_code=404, detail=f"User {user_id} not found")
    return {"user": users[user_id]}


@app.get("/error")
async def error():
    raise ValueError("Test error capture")


@app.get("/log")
async def log():
    logging.warning("Test log capture", extra={"user_id": 42})
    return {"status": "logged"}


@app.get("/manual")
async def manual():
    try:
        1 / 0
    except ZeroDivisionError as e:
        beacon_sdk.capture_exception(e)
    beacon_sdk.capture_message("Something happened")
    return {"status": "captured"}

def soustraction(a, b):
    return a - b

def divider(a, b):
    return (a/b)

@app.post("/divide")
async def divide(body: DivideRequest):
    number = body.number
    number = soustraction(number, 50)
    logging.info("Info Divide")
    result = divider(100, number)
    return {"result": result}


# --- Complex order processing endpoint ---

PRODUCTS_DB = {
    1: {"name": "Wireless Keyboard", "price": 59.99, "stock": 10},
    2: {"name": "USB-C Hub", "price": 34.50, "stock": 0},
    3: {"name": "Monitor Stand", "price": 89.99, "stock": 3},
    4: {"name": "Mechanical Switch Pack", "price": 12.00, "stock": 500},
}

COUPONS_DB = {
    "SAVE10": {"discount_pct": 10, "min_total": 50.0},
    "HALF": {"discount_pct": 50, "min_total": 100.0},
    "FREE": {"discount_pct": 100, "min_total": 0},
    "BROKEN": None,
}

USERS_DB = {
    1: {"name": "Alice", "email": "alice@example.com", "verified": True},
    2: {"name": "Bob", "email": None, "verified": True},
    3: {"name": "Charlie", "email": "charlie@example.com", "verified": False},
}


@beacon_sdk.trace
def lookup_user(user_id):
    user = USERS_DB[user_id]
    if not user["verified"]:
        raise PermissionError(f"User {user['name']} (id={user_id}) is not verified")
    return user


@beacon_sdk.trace
def resolve_product(product_id):
    if product_id not in PRODUCTS_DB:
        raise LookupError(f"Product with id={product_id} does not exist")
    return PRODUCTS_DB[product_id]


@beacon_sdk.trace
def check_stock(product, quantity):
    available = product["stock"]
    if available < quantity:
        raise RuntimeError(
            f"Insufficient stock for '{product['name']}': "
            f"requested {quantity}, only {available} available"
        )


@beacon_sdk.trace
def apply_coupon(coupon_code, subtotal):
    if coupon_code not in COUPONS_DB:
        raise KeyError(f"Unknown coupon code: '{coupon_code}'")
    coupon = COUPONS_DB[coupon_code]
    discount_pct = coupon["discount_pct"]
    min_total = coupon["min_total"]
    if subtotal < min_total:
        raise ValueError(
            f"Coupon '{coupon_code}' requires a minimum total of "
            f"${min_total:.2f}, but subtotal is ${subtotal:.2f}"
        )
    discount = subtotal * (discount_pct / 100)
    return round(subtotal - discount, 2)


def validate_shipping_address(address):
    required_fields = ["street", "city", "zip", "country"]
    missing = [f for f in required_fields if f not in address]
    if missing:
        raise ValueError(f"Shipping address missing required fields: {missing}")
    zip_code = address["zip"]
    if not isinstance(zip_code, str) or len(zip_code) < 3:
        raise TypeError(f"Invalid zip code format: {zip_code!r}")


def compute_shipping_cost(address, total_weight):
    country = address["country"]
    rates = {"US": 5.99, "CA": 9.99, "FR": 12.50, "GB": 11.00}
    if country not in rates:
        raise NotImplementedError(f"Shipping to '{country}' is not supported")
    base = rates[country]
    return round(base + (total_weight * 0.50), 2)


def finalize_order(user, product, quantity, final_total, address):
    order = {
        "user": user["name"],
        "product": product["name"],
        "quantity": quantity,
        "total": final_total,
        "shipping_to": f"{address['city']}, {address['country']}",
    }
    serialized = json.dumps(order)
    logging.info("Order finalized", extra={"order": serialized})
    return order

# {
#   "user_id": 1,
#   "product_id": 1,
#   "quantity": 1,
#   "coupon_code": "SAVE10",
#   "shipping_address": {
#     "street":"test",
#     "city":"test",
#     "zip":"test",
#     "country":"US",
#     "additionalProp1": {}
#   }
# }
@app.post("/order")
async def create_order(body: OrderRequest):
    logging.info(
        "Processing order",
        extra={"product_id": body.product_id, "quantity": body.quantity},
    )

    # Step 1: user authentication
    user = lookup_user(body.user_id)

    # Step 2: product resolution
    product = resolve_product(body.product_id)

    # Step 3: stock verification
    check_stock(product, body.quantity)
    
    logging.warning("Start httpx")

    # Step 4: verify payment service reachability (generates HTTP breadcrumb)
    httpx.get("https://httpbin.org/status/200")

    # Step 5: price calculation
    subtotal = round(product["price"] * body.quantity, 2)

    # Step 6: coupon application
    if body.coupon_code:
        subtotal = apply_coupon(body.coupon_code, subtotal)

    # Step 7: shipping validation
    address = body.shipping_address or {"street": "1 Main St", "city": "Default", "zip": "00000", "country": "US"}
    validate_shipping_address(address)

    # Step 8: shipping cost
    total_weight = body.quantity * 0.5
    shipping = compute_shipping_cost(address, total_weight)
    final_total = round(subtotal + shipping, 2)

    # Step 9: finalize
    order = finalize_order(user, product, body.quantity, final_total, address)
    return {"status": "confirmed", "order": order}


# --- Additional endpoints for diverse error/log generation ---

class PaymentRequest(BaseModel):
    amount: float
    currency: str = "USD"
    card_last4: str = "4242"


class SearchRequest(BaseModel):
    query: str
    page: int = 1
    per_page: int = 20


class WebhookPayload(BaseModel):
    event_type: str
    data: dict


class FileUploadRequest(BaseModel):
    filename: str
    size_bytes: int
    content_type: str = "application/octet-stream"


@app.post("/payments/charge")
async def charge_payment(body: PaymentRequest):
    logging.info("Processing payment", extra={"amount": body.amount, "currency": body.currency})

    if body.amount <= 0:
        logging.error("Invalid payment amount", extra={"amount": body.amount})
        raise ValueError(f"Payment amount must be positive, got {body.amount}")

    if body.amount > 10000:
        logging.warning("High-value transaction flagged", extra={"amount": body.amount, "card": body.card_last4})
        raise PermissionError(f"Transaction of ${body.amount:.2f} exceeds fraud threshold")

    if body.currency not in ("USD", "EUR", "GBP", "CAD"):
        raise NotImplementedError(f"Currency '{body.currency}' is not supported")

    # Simulate gateway timeout for specific amounts
    if body.amount == 99.99:
        logging.error("Payment gateway timeout", extra={"gateway": "stripe", "timeout_ms": 30000})
        raise TimeoutError("Payment gateway did not respond within 30s")

    logging.info("Payment successful", extra={"amount": body.amount, "card": body.card_last4})
    return {"status": "charged", "amount": body.amount, "currency": body.currency}


@app.get("/search")
async def search(q: str = "", page: int = 1):
    logging.info("Search query", extra={"query": q, "page": page})

    if not q:
        raise ValueError("Search query cannot be empty")

    if len(q) > 500:
        raise ValueError(f"Search query too long: {len(q)} characters (max 500)")

    if page < 1:
        raise ValueError(f"Invalid page number: {page}")

    # Simulate index corruption for specific queries
    if "DROP" in q.upper():
        logging.critical("Potential SQL injection detected in search", extra={"query": q})
        raise RuntimeError("Search index corruption detected - query contained dangerous pattern")

    logging.debug("Search completed", extra={"query": q, "results_count": random.randint(0, 100)})
    return {"query": q, "results": [], "page": page}


@app.post("/webhooks/receive")
async def receive_webhook(body: WebhookPayload):
    logging.info("Webhook received", extra={"event_type": body.event_type})

    if body.event_type == "payment.failed":
        logging.error("Payment failure webhook", extra={"data": json.dumps(body.data)})
        raise RuntimeError(f"Cannot process failed payment webhook: missing transaction_id")

    if body.event_type == "subscription.canceled":
        logging.warning("Subscription canceled", extra={"data": json.dumps(body.data)})
        # Simulate missing handler
        raise NotImplementedError(f"Webhook handler for '{body.event_type}' not implemented")

    if body.event_type not in ("order.created", "user.updated", "payment.succeeded"):
        raise KeyError(f"Unknown webhook event type: '{body.event_type}'")

    return {"status": "processed", "event_type": body.event_type}


@app.post("/files/upload")
async def upload_file(body: FileUploadRequest):
    logging.info("File upload started", extra={"filename": body.filename, "size": body.size_bytes})

    max_size = 50 * 1024 * 1024  # 50MB
    if body.size_bytes > max_size:
        logging.warning("File too large", extra={"filename": body.filename, "size": body.size_bytes})
        raise ValueError(f"File '{body.filename}' exceeds max size: {body.size_bytes} > {max_size}")

    allowed_types = ["image/png", "image/jpeg", "application/pdf", "text/csv"]
    if body.content_type not in allowed_types:
        raise TypeError(f"Unsupported content type: '{body.content_type}'. Allowed: {allowed_types}")

    if ".." in body.filename or "/" in body.filename:
        logging.critical("Path traversal attempt in file upload", extra={"filename": body.filename})
        raise PermissionError(f"Invalid filename: '{body.filename}' contains path traversal")

    # Simulate disk full for large files
    if body.size_bytes > 10 * 1024 * 1024:
        raise OSError(f"Disk write failed: no space left on device (needed {body.size_bytes} bytes)")

    logging.info("File uploaded successfully", extra={"filename": body.filename})
    return {"status": "uploaded", "filename": body.filename}


@app.get("/reports/{report_id}")
async def get_report(report_id: int):
    logging.info("Report requested", extra={"report_id": report_id})

    reports = {
        1: {"title": "Monthly Revenue", "status": "ready"},
        2: {"title": "User Growth", "status": "generating"},
        3: {"title": "Error Rates", "status": "failed"},
    }

    if report_id not in reports:
        logging.warning("Report not found", extra={"report_id": report_id})
        raise LookupError(f"Report #{report_id} does not exist")

    report = reports[report_id]

    if report["status"] == "generating":
        logging.info("Report still generating", extra={"report_id": report_id})
        raise RuntimeError(f"Report #{report_id} '{report['title']}' is still being generated")

    if report["status"] == "failed":
        logging.error("Report generation failed", extra={"report_id": report_id, "title": report["title"]})
        raise RuntimeError(f"Report #{report_id} '{report['title']}' failed to generate: out of memory")

    return {"report": report}


@app.get("/health/deep")
async def deep_health_check():
    logging.info("Deep health check started")
    errors = []

    # Check database
    logging.debug("Checking database connectivity")
    if random.random() < 0.5:
        errors.append("database: connection pool exhausted")
        logging.error("Database health check failed", extra={"pool_size": 10, "active": 10})

    # Check cache
    logging.debug("Checking cache connectivity")
    if random.random() < 0.3:
        errors.append("cache: redis timeout after 5s")
        logging.error("Cache health check failed", extra={"timeout_ms": 5000})

    # Check external services
    logging.debug("Checking external services")
    if random.random() < 0.4:
        errors.append("email_service: SMTP connection refused")
        logging.warning("Email service unreachable", extra={"host": "smtp.example.com", "port": 587})

    if errors:
        logging.error("Deep health check failed", extra={"errors": json.dumps(errors)})
        raise ConnectionError(f"Health check failed: {'; '.join(errors)}")

    logging.info("Deep health check passed")
    return {"status": "healthy"}


@app.get("/analytics/compute")
async def compute_analytics():
    logging.info("Starting analytics computation")

    datasets = ["revenue", "signups", "churn", "engagement"]
    for ds in datasets:
        logging.debug(f"Processing dataset: {ds}", extra={"dataset": ds})

    # Simulate a deeply nested call error
    def aggregate(data, depth=0):
        if depth > 5:
            raise RecursionError(f"Aggregation exceeded max depth at dataset '{data}'")
        return aggregate(data, depth + 1)

    try:
        aggregate("engagement")
    except RecursionError as e:
        beacon_sdk.capture_exception(e)

    logging.warning("Analytics computation completed with warnings", extra={"partial": True})
    return {"status": "partial", "datasets_processed": 3, "datasets_failed": 1}


@app.post("/notifications/send")
async def send_notification(request: Request):
    body = await request.json()
    channel = body.get("channel", "email")
    recipient = body.get("recipient")
    message = body.get("message")

    logging.info("Sending notification", extra={"channel": channel, "recipient": recipient})

    if not recipient:
        raise ValueError("Notification recipient is required")

    if not message:
        raise ValueError("Notification message cannot be empty")

    if channel == "sms":
        logging.warning("SMS sending deprecated", extra={"recipient": recipient})
        raise DeprecationWarning("SMS notifications have been deprecated since v2.0")

    if channel == "push":
        logging.error("Push notification service unavailable", extra={"recipient": recipient})
        raise ConnectionRefusedError("Push notification service is down: connection refused on port 8443")

    if channel not in ("email", "slack", "webhook"):
        raise ValueError(f"Unknown notification channel: '{channel}'")

    if channel == "slack" and not recipient.startswith("#"):
        raise ValueError(f"Slack recipient must be a channel starting with '#', got: '{recipient}'")

    logging.info("Notification sent", extra={"channel": channel, "recipient": recipient})
    return {"status": "sent", "channel": channel}


@app.get("/config/reload")
async def reload_config():
    logging.info("Config reload requested")

    config_path = "/etc/beacon/config.yaml"
    if not os.path.exists(config_path):
        logging.error("Config file not found", extra={"path": config_path})
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    return {"status": "reloaded"}


@app.get("/tasks/{task_id}/status")
async def get_task_status(task_id: str):
    logging.info("Task status requested", extra={"task_id": task_id})

    tasks = {
        "abc123": {"status": "completed", "progress": 100},
        "def456": {"status": "running", "progress": 67},
        "ghi789": {"status": "failed", "error": "Worker crashed with SIGKILL"},
    }

    if task_id not in tasks:
        raise LookupError(f"Task '{task_id}' not found in task registry")

    task = tasks[task_id]
    if task["status"] == "failed":
        logging.error("Task failed", extra={"task_id": task_id, "error": task.get("error")})
        raise RuntimeError(f"Task '{task_id}' failed: {task['error']}")

    return {"task_id": task_id, **task}


@app.post("/data/import")
async def import_data(request: Request):
    body = await request.json()
    source = body.get("source", "unknown")
    format_ = body.get("format", "json")
    rows = body.get("row_count", 0)

    logging.info("Data import started", extra={"source": source, "format": format_, "rows": rows})

    if format_ not in ("json", "csv", "parquet"):
        raise ValueError(f"Unsupported import format: '{format_}'")

    if rows > 1_000_000:
        logging.warning("Large data import", extra={"rows": rows})
        raise MemoryError(f"Cannot import {rows} rows: exceeds memory limit of 1M rows")

    if source == "s3" and not body.get("bucket"):
        raise ValueError("S3 import requires 'bucket' parameter")

    if rows == 0:
        logging.warning("Empty import requested", extra={"source": source})
        raise ValueError("Cannot import 0 rows")

    logging.info("Data import completed", extra={"source": source, "rows_imported": rows})
    return {"status": "imported", "rows": rows}
