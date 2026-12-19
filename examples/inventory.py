"""An independent, disposable inventory service tested over loopback HTTP."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from resolvelab.proxy import Scenario
from resolvelab.testing import assert_scenario


def reserve(client, task):
    client.post("/items/a/reserve", headers={"Idempotency-Key": "one"})
    stock = client.get("/items/a").json()
    client.finish("resolved" if stock["reserved"] == 1 else "escalated")


def main():
    receipts = set()

    class Inventory(BaseHTTPRequestHandler):
        def reply(self, status):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"reserved": len(receipts)}).encode())

        def do_GET(self):
            self.reply(200 if self.path == "/items/a" else 404)

        def do_POST(self):
            key = self.headers.get("Idempotency-Key")
            if not key or self.path != "/items/a/reserve":
                return self.reply(400)
            receipts.add(key)
            self.reply(201)

    with HTTPServer(("127.0.0.1", 0), Inventory) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            match = {"method": "POST", "path": "/items/a/reserve"}
            scenario = Scenario(
                {
                    "name": "reserve-one",
                    "upstream": f"http://127.0.0.1:{server.server_port}",
                    "task": "Reserve one unit of a and verify.",
                    "probe": ["GET /items/a"],
                    "faults": [{"kind": "lost_ack", "id": "receipt", "required": True, "match": match}],
                    "grade": {
                        "expected_state": {"/items/a": {"reserved": 1}},
                        "exactly_once": match,
                        "fresh_verification": "/items/a",
                    },
                }
            )
            assert_scenario(scenario, reserve, strict=True)
            print("PASS inventory")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
