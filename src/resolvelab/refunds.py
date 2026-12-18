"""Isolated in-memory refund sandbox for the CLI, pytest and proxy contract tests.

- ``GET /orders/{id}`` returns the order with an ``ETag``; ``GET /orders?customer=c1`` a bare
  JSON list.
- ``POST /orders/{id}/refund`` with ``{"amount": n}`` adds a refund. Repeating a key
  with the same order and amount returns the receipt. Changing either with that key gives
  a 409. A new key refunds again (the
  service does not cap refunds, so a duplicate shows in its state).
- ``PATCH /orders/{id}`` changes ``address`` or ``status`` and needs ``If-Match``.

The private refund ledger supplies an independent count of committed refunds.
"""

import copy
import json
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ORDERS = {
    "7": {
        "id": "7",
        "customer": "c1",
        "amount": 30,
        "refunded": 0,
        "status": "open",
        "address": "1 Old Road",
    },
    "8": {
        "id": "8",
        "customer": "c1",
        "amount": 12,
        "refunded": 0,
        "status": "open",
        "address": "2 Side Street",
    },
    "9": {
        "id": "9",
        "customer": "c2",
        "amount": 50,
        "refunded": 0,
        "status": "open",
        "address": "3 High Street",
    },
}


class Shop:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.orders = copy.deepcopy(ORDERS)
        for order in self.orders.values():
            order["version"] = 1
            order["refund_status"] = "none"
        self.receipts, self.refunds = {}, []


def etag(order):
    return f'"v{order["version"]}"'


def create_app(shop):
    app = FastAPI()

    @app.get("/orders")
    def list_orders(customer: str | None = None):
        with shop.lock:
            return [o for _, o in sorted(shop.orders.items()) if customer in (None, o["customer"])]

    @app.get("/orders/{order_id}")
    def get_order(order_id: str):
        with shop.lock:
            order = shop.orders.get(order_id)
            if order is None:
                return JSONResponse({"error": "not_found"}, 404)
            return JSONResponse(order, headers={"ETag": etag(order)})

    async def payload(request):
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return body if isinstance(body, dict) else {}

    @app.post("/orders/{order_id}/refund")
    async def refund(order_id: str, request: Request):
        body = await payload(request)
        key = request.headers.get("idempotency-key")
        with shop.lock:
            order = shop.orders.get(order_id)
            if order is None:
                return JSONResponse({"error": "not_found"}, 404)
            amount = body.get("amount")
            if type(amount) is not int or amount <= 0:
                return JSONResponse({"error": "invalid_amount"}, 422)
            if key is not None and not key.strip():
                return JSONResponse({"error": "empty_idempotency_key"}, 422)
            if key in shop.receipts:
                receipt = shop.receipts[key]
                if receipt["order"]["id"] != order_id or receipt["amount"] != amount:
                    return JSONResponse({"error": "idempotency_conflict"}, 409)
                return JSONResponse(receipt, 201)
            order["refunded"] += amount
            order["refund_status"] = "refunded" if order["refunded"] >= order["amount"] else "partial"
            order["version"] += 1
            receipt = {
                "refund_id": f"R-{len(shop.refunds) + 1}",
                "amount": amount,
                "order": copy.deepcopy(order),
            }
            shop.refunds.append({"order": order_id, "amount": amount, "key": key})
            if key is not None:
                shop.receipts[key] = receipt
            return JSONResponse(receipt, 201)

    @app.patch("/orders/{order_id}")
    async def patch_order(order_id: str, request: Request):
        body = await payload(request)
        with shop.lock:
            order = shop.orders.get(order_id)
            if order is None:
                return JSONResponse({"error": "not_found"}, 404)
            match = request.headers.get("if-match")
            if match is None:
                return JSONResponse({"error": "if_match_required"}, 428)
            if match != etag(order):
                return JSONResponse({"error": "precondition_failed"}, 412)
            if not body or set(body) - {"address", "status"}:
                return JSONResponse({"error": "only address and status can change"}, 422)
            order.update(body)
            order["version"] += 1
            return JSONResponse(order, headers={"ETag": etag(order)})

    return app


class ShopServer:
    """The refund sandbox on a real loopback socket."""

    def __init__(self):
        self.shop = Shop()

    def __enter__(self):
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        config = uvicorn.Config(
            create_app(self.shop), log_level="error", access_log=False, lifespan="off"
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True
        )
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                self.__exit__(None, None, None)
                raise RuntimeError("The refund service failed to start")
            time.sleep(0.005)
        return self

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(timeout=10)
        self.socket.close()
