from fastapi import FastAPI
from pydantic import BaseModel
import beacon_sdk
import logging


class DivideRequest(BaseModel):
    number: float

app = FastAPI()

beacon_sdk.init(
    dsn="http://localhost:8005/ingest/f2c14a19-a8c6-4400-be87-7ef1426ef27b?key=f5068bac36653ae8104f67590def2574",
    service="demo-app",
)
app.add_middleware(beacon_sdk.get_middleware())


@app.get("/ok")
async def ok():
    return {"status": "ok"}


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
