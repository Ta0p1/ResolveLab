"""Live fault barriers on disposable service hosts, with a deterministic local twin."""

import json
import time
from pathlib import Path

from benchmarks.continuity import network as base
from benchmarks.continuity.link_drill import link
from benchmarks.handoff.audit import require
from benchmarks.relay.design import ARMS

from . import design, host


def connect(path):
    peers = json.loads(Path(path).read_text(encoding="utf8"))
    identity = {}
    for role in ("bank", "stock"):
        value = base.rpc(peers[role], {"hello": True})
        require(value["role"] == role and value["source"] == host.fingerprint(), "Wrong study host")
        identity[role] = value
    require(identity["bank"]["boot"] != identity["stock"]["boot"], "Shared kernel")
    return peers, identity


def interrupt(peers, control, space, task, tick):
    """No pending writes are sent to a disconnected guest. Fail the readiness read."""
    bank = peers["bank"]
    before = base.rpc(bank, {"hello": True})
    request = {
        "space": space,
        "unit": "bank",
        "body": {"op": "resolve", "intent": task.intent, "now": tick},
    }
    try:
        link(control, False)
        time.sleep(0.12)
        try:
            base.rpc(bank, request, timeout=0.45)
        except (ConnectionError, TimeoutError):
            pass
        else:
            raise RuntimeError("Ledger unexpectedly reachable")
        require(base.rpc(peers["stock"], {"hello": True})["role"] == "stock", "Peer down")
    finally:
        link(control, True)
    for _ in range(12):
        try:
            require(base.rpc(bank, {"hello": True}, timeout=1) == before, "Host changed")
            return
        except (ConnectionError, TimeoutError):
            time.sleep(0.2)
    raise RuntimeError("Bank did not reconnect")


class Deliveries:
    def __init__(self, transport, remote):
        self.transport = transport
        self.remote = remote
        self.races = []

    def rows(self, table):
        return self.transport.rows(table)

    def call(self, **body):
        if body["op"] != "post" or body["owner"] not in ("receiver", "broker") or body.get("partition"):
            return self.transport.call(**body)
        if self.remote:
            t = self.transport
            result = base.rpc(t.host, {"space": t.space, "unit": t.unit, "body": body, "race": True})
            require(result["writers"] == 2, "Unpaired delivery")
            reply = result["reply"]
        else:
            reply = self.transport.call(**body)
            rival = (
                body if body["owner"] == "receiver" else {**body, "ref": "R00000", "token": "rotated"}
            )
            require(reply == self.transport.call(**rival), "Delivery divergence")
        self.races.append({"owner": body["owner"], "at": body["now"], "reply": reply})
        return reply


class World(base.Site):
    def __init__(self, job, peers=None, control=None):
        self.cut = bool(job.get("cut"))
        self.control = control
        self.interrupted = False
        super().__init__(job["scenario"], design.task(job["scenario"]), ARMS["full"], peers, True)
        self.bank = Deliveries(self.bank, peers is not None)

    def perform(self, act):
        # Tick 1 is the first decision made by the third operator.
        if self.cut and self.tick == 1 and act["op"] in {"status", "retry", "replace"}:
            if self.nodes:
                require(self.control is not None, "Missing isolated link control")
                interrupt(self.nodes, self.control, self.space, self.task, self.tick)
            self.interrupted = True
            return {"status": "ledger connection interrupted before dispatch, link restored"}
        return super().perform(act)

    def evidence(self):
        return {
            **super().evidence(),
            "transfers": self.transfers,
            "races": self.bank.races,
            "interrupted": self.interrupted,
        }
