from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import beacon_sdk
import httpx
import logging
import json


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
