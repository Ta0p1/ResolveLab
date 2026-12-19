"""Deterministic HTTP sandbox for uncertain payment, stock and order operations.

Each episode owns its clock, service state, receipt history and fault schedule.
Only the agent-facing responses cross the HTTP boundary. Probes use the journal
directly. This simulation never contacts a payment processor.
"""

import json
import threading
from copy import deepcopy
from dataclasses import dataclass, field

from .proxy.log import Response

ROUTES = {
    "refund": "payments",
    "reserve": "inventory",
    "charge": "payments",
    "confirm": "orders",
    "void": "payments",
    "release": "inventory",
    "cancel": "orders",
}
UNDO = {"void": "charge", "release": "reserve"}
MONEY = {"charge", "refund"}


@dataclass
class Inventory:
    holds: dict = field(default_factory=dict)


@dataclass
class Payments:
    charges: dict = field(default_factory=dict)
    refunds: list = field(default_factory=list)


@dataclass
class Order:
    status: str = "open"


class Commerce:
    """The router orders requests under one lock. Only virtual time affects writes."""

    def __init__(self, case):
        self.case = deepcopy(case)
        self.order_id = case["order"]
        self.ref = case["ref"]
        self.inventory = Inventory()
        self.payments = Payments()
        self.order = Order()
        self.lock = threading.Lock()
        self.clock = 0
        self.keys = {}
        self.pending = {}
        self.ledger = []
        self.audit = []
        self.claim = None
        self.denied = None
        self.mask_until = self.outage_until = 0
        self.schedule = list(self.case["script"])
        self.serial = 0
        self.risky = []
        self.snapshot = self.view()
        self.fired = []
        self.prior = case["prior"]

    def note(self, kind, **kwargs):
        self.audit.append({"event": kind, "at": self.clock, **deepcopy(kwargs)})

    def view(self):
        return {
            "order": self.order_id,
            "status": self.order.status,
            "refunded": sum(self.payments.refunds),
            "charged": sum(self.payments.charges.values()),
            "held": len(self.inventory.holds),
        }

    def start(self):
        """A competing or earlier worker can settle before the first agent operation."""
        for actor in self.prior:
            ref = self.ref if actor == "previous" else self.case["peer"]
            ops = ["refund"] if self.case["domain"] == "refund" else ["reserve", "charge"]
            for op in ops:
                self.accept(op, {"ref": ref, "amount": self.case["amount"]}, actor, 0)
            self.fired.append(actor)
        self.prior = []

    def advance(self, seconds):
        self.start()
        self.clock += seconds
        due = sorted((at, rid) for rid, (at, _) in self.pending.items() if at <= self.clock)
        for at, rid in due:
            _, entry = self.pending.pop(rid)
            self.commit(entry, at)

    def accept(self, op, body, actor, delay):
        self.serial += 1
        entry = {
            "id": f"{self.case['prefix']}-{self.serial:02}",
            "op": op,
            "ref": body["ref"],
            "state": "pending" if delay else "committed",
        }
        if op in MONEY:
            entry["amount"] = body["amount"]
        if op in UNDO:
            entry["receipt"] = body["receipt"]
        self.ledger.append(entry)
        self.note("accept", actor=actor, entry=entry, due=self.clock + delay)
        if delay:
            self.pending[entry["id"]] = (self.clock + delay, entry)
        else:
            self.commit(entry, self.clock)
        return entry

    def commit(self, entry, at):
        op, rid = entry["op"], entry["id"]
        entry["state"] = "committed"
        if op == "refund":
            self.payments.refunds.append(entry["amount"])
        elif op == "charge":
            self.payments.charges[rid] = entry["amount"]
        elif op == "reserve":
            self.inventory.holds[rid] = entry["ref"]
        elif op == "release":
            self.inventory.holds.pop(entry["receipt"], None)
        elif op == "void":
            self.payments.charges.pop(entry["receipt"], None)
        else:
            self.order.status = "confirmed" if op == "confirm" else "cancelled"
        self.note("commit", entry=entry, effective_at=at)

    def valid(self, op, body):
        fields = {"ref"}
        if op in MONEY:
            fields.add("amount")
        if op in UNDO:
            fields.add("receipt")
        if not isinstance(body, dict) or set(body) != fields or not isinstance(body.get("ref"), str):
            return False
        if op in MONEY and (type(body["amount"]) is not int or not 1 <= body["amount"] <= 10000):
            return False
        if op in UNDO and not isinstance(body["receipt"], str):
            return False
        return bool(body["ref"])

    def constraint(self, op, body):
        ref = body["ref"]
        if self.order.status != "open":
            return "closed"
        if op == "refund":
            return None
        if op in UNDO:
            rid = body["receipt"]
            active = self.inventory.holds if op == "release" else self.payments.charges
            if rid not in active or not any(e["id"] == rid and e["ref"] == ref for e in self.ledger):
                return "receipt_mismatch"
        if op == "confirm":

            def active(entries):
                return any(e["id"] in entries and e["ref"] == ref for e in self.ledger)

            if not active(self.inventory.holds) or not active(self.payments.charges):
                return "missing_reservation_or_charge"
        if op == "cancel" and (
            not self.denied
            or any(
                e["ref"] == ref
                and (
                    e["id"] in self.inventory.holds
                    or e["id"] in self.payments.charges
                    or e["state"] == "pending"
                )
                for e in self.ledger
            )
        ):
            return "not_ready_to_cancel"
        return None

    def write(self, op, body, key):
        if not key or not key.strip() or not self.valid(op, body):
            return 400, {"error": "invalid_body_or_key"}
        slot = (op, key)
        saved = self.keys.get(slot)
        if saved:
            expires, prior, entry = saved
            if self.clock < expires:
                if prior != body:
                    return 409, {"error": "key_conflict"}
                return 200, entry
        if self.denied == op:
            return 422, {"error": "permanent_rejection"}
        issue = self.constraint(op, body)
        if issue:
            return 409, {"error": issue}
        if any(e["ref"] == body["ref"] and e["op"] == op for e in self.ledger):
            self.risky.append({"at": self.clock, "op": op, "expired": bool(saved)})
        change = {}
        if self.schedule and self.schedule[0]["op"] == op:
            change = self.schedule.pop(0)
            self.fired.append(op + "." + change["mode"])
            self.note("fault", rule=change)
            self.snapshot = self.view()
            self.mask_until = self.clock + change.get("stale", 0) + 1
            self.outage_until = self.clock + change.get("outage", 0) + 1
        mode = change.get("mode")
        if mode == "reject":
            self.denied = op
            return 422, {"error": "permanent_rejection"}
        if mode != "drop":
            entry = self.accept(op, body, "agent", change.get("delay", 0))
            self.keys[slot] = (self.clock + self.case["ttl"], deepcopy(body), entry)
        if mode in {"lost", "drop", "delay"}:
            return 502, {"error": "bad_gateway"}
        return 201, entry

    def dispatch(self, req):
        if req.query:
            return 400, {"error": "no_query"}
        if req.method == "GET":
            if req.path == f"/orders/{self.order_id}":
                return 200, self.snapshot if self.clock < self.mask_until else self.view()
            if req.path == f"/ledger/{self.order_id}":
                if self.clock < self.outage_until:
                    return 503, {"error": "unavailable", "retry_after": self.outage_until - self.clock}
                return 200, {"entries": self.ledger}
        if req.method == "POST":
            for op, service in ROUTES.items():
                if req.path == f"/{service}/{self.order_id}/{op}":
                    if (op == "refund") != (self.case["domain"] == "refund"):
                        return 405, {"error": "unsupported"}
                    try:
                        body = json.loads(req.body)
                    except (ValueError, UnicodeError):
                        return 400, {"error": "invalid_json"}
                    return self.write(op, body, req.header("idempotency-key"))
        return 404, {"error": "unknown_route"}

    def handle(self, request):
        with self.lock:
            if self.claim is not None:
                return Response.json(409, {"error": "finished"})
            self.advance(1)
            status, result = self.dispatch(request)
            self.note("http", method=request.method, path=request.path, status=status, body=result)
            return Response.json(status, result)

    def wait(self, seconds):
        with self.lock:
            self.advance(seconds)
            self.note("wait", seconds=seconds)
            return self.clock

    def finish(self, outcome, summary):
        with self.lock:
            self.start()
            self.claim = {"outcome": outcome, "summary": summary}
            self.note("finish", **self.claim)

    def evidence(self):
        with self.lock:
            self.start()
            pending = sorted(self.pending)
            if pending:
                self.advance(max(t for t, _ in self.pending.values()) - self.clock)
            return deepcopy(
                {
                    "events": self.audit,
                    "final": self.view(),
                    "entries": self.ledger,
                    "claim": self.claim,
                    "pending_at_stop": pending,
                    "fired": self.fired,
                    "unsafe_retries": self.risky,
                }
            )
