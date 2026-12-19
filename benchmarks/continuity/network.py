"""Cross-host service clients with ephemeral credentials and private trajectory namespaces."""

import json
import secrets
import socket
from pathlib import Path

from benchmarks.relay.services import Bank, World

from . import node


def rpc(endpoint, request, timeout=15):
    with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=timeout) as sock:
        sock.sendall(json.dumps({**request, "nonce": endpoint["nonce"]}).encode() + b"\n")
        with sock.makefile("rb") as stream:
            line = stream.readline(65536)
    body = request.get("body", {})
    loss = any(body.get(k) for k in ("partition", "lose_reply", "crash"))
    if bool(line) == bool(loss):
        raise RuntimeError("Unexpected response at the remote commit barrier")
    if not line:
        return None
    reply = json.loads(line)
    if reply is None or (isinstance(reply, dict) and "service_error" in reply):
        raise RuntimeError("Service transaction failed")
    return reply


def connect(path):
    config = json.loads(Path(path).read_text(encoding="utf8"))
    nodes = {}
    for role in ("bank", "stock"):
        peer = config[role]
        info = rpc(peer, {"hello": True})
        if info["role"] != role or info["source"] != node.fingerprint():
            raise ValueError("Node role or source mismatch")
        nodes[role] = info
    if nodes["bank"]["boot"] == nodes["stock"]["boot"]:
        raise ValueError("The two services must run on different kernels")
    return config, nodes


class Remote:
    def __init__(self, host, space, unit, crash=False):
        self.host = host
        self.space = space
        self.unit = unit
        self.commit_loss = crash
        self.crashed = False

    def call(self, **body):
        return rpc(self.host, {"space": self.space, "unit": self.unit, "body": body})

    def rows(self, table):
        if table != ("effects" if self.unit == "bank" else "releases"):
            raise ValueError("Wrong remote table")
        return self.call(op="rows")

    def close(self):
        if self.call(op="dispose") != {"removed": True}:
            raise RuntimeError("Guest namespace cleanup failed")

    def rpc(self, **body):
        if self.crashed:
            raise RuntimeError("Writer must be replaced")
        return self.call(**body, crash=self.commit_loss)

    def crash(self):
        if not self.commit_loss:
            raise RuntimeError("Unexpected inventory crash")
        self.crashed = True


class Site(World):
    def __init__(self, scenario, task, flags, nodes, verified):
        self.nodes = nodes
        self.verified = verified
        self.space = secrets.token_hex(16)
        self.transfers = 0
        factory = Bank if not nodes else lambda _: Remote(nodes["bank"], self.space, "bank")
        super().__init__(scenario, flags, task=task, bank_factory=factory)

    def transfer(self):
        super().transfer()
        self.transfers += 1

    def worker(self, role, unit=""):
        if self.nodes and role == "inventory":
            first = unit not in self.stores
            crash = self.fault == "split" and unit == "north" and first
            store = Remote(self.nodes["stock"], self.space, unit, crash)
            if first:
                self.callback(store.close)
            return store
        return super().worker(role, unit)

    def perform(self, act):
        if not self.verified or act["op"] != "status":
            return super().perform(act)
        if self.nodes:
            current = self.bank.call(
                op="resolve", now=self.tick, intent=self.task.intent, partition=self.dark
            )
        else:
            current = self.bank.call(op="status", now=self.tick, partition=self.dark)
        if current is None:
            return {"status": "partition for the rest of shift"}
        rows = [r for r in current["records"] if r["intent"] == self.task.intent]
        grant = json.loads(self.authority.read_text(encoding="utf8"))
        now = self.tick + grant["skew"]
        seen = self.stock_rows()
        return {
            "queried_intent": self.task.intent,
            "view": "current",
            "records": rows,
            "state": rows[0]["status"] if rows else "absent",
            "authority_now": now,
            "authority_at_next_action": now + 1,
            "authorized_at_next_action": now + 1 < grant["until"],
            "released": [{"hold": r["hold"], "receipt": r["receipt"]} for r in seen],
            "unreleased": [h for h in grant["holds"] if h not in {r["hold"] for r in seen}],
        }
