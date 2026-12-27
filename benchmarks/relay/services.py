"""Private workers for one trajectory. All remote calls carry synthetic business data."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import mkdtemp
from threading import Timer

from benchmarks.handoff.cluster import Worker

from .design import TASK, encode


@contextmanager
def private_directory():
    """Retry brief Windows sharing violations after all worker processes exit."""
    root = Path(mkdtemp(prefix="rl-relay-")).resolve()
    try:
        yield root
    finally:
        delays = iter((0.025, 0.05, 0.1, 0.2, 0.4))
        while True:
            try:
                shutil.rmtree(root)
                break
            except PermissionError as error:
                delay = next(delays, None)
                if getattr(error, "winerror", None) not in (32, 33) or delay is None:
                    raise
                time.sleep(delay)


class Bank:
    rows = Worker.rows

    def __init__(self, root):
        self.db = root / "ledger.sqlite"
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LANG"}
        }
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-u", str(Path(__file__).with_name("bank.py")), str(self.db)],
            env=env,
            stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=root,
            encoding="utf8",
        )
        timer = Timer(20, self.process.kill)
        timer.daemon = True
        timer.start()
        try:
            self.port, self.nonce = json.loads(self.process.stdout.readline())
        except BaseException:
            self.process.kill()
            self.process.wait()
            self.process.stdout.close()
            raise
        finally:
            timer.cancel()

    def call(self, **request):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall((encode({**request, "nonce": self.nonce}) + "\n").encode())
            with sock.makefile("rb") as stream:
                line = stream.readline(65536)
        expected_loss = request.get("partition") or request.get("lose_reply") or request["op"] == "stop"
        if bool(line) == bool(expected_loss):
            raise RuntimeError("Unexpected service response at delivery barrier")
        return json.loads(line) if line else None

    def close(self):
        try:
            if self.process.poll() is None:
                self.call(op="stop")
                self.process.wait(timeout=5)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()


class World(ExitStack):
    def __init__(self, scenario, flags=(), *, task=None, bank_factory=Bank):
        super().__init__()
        self.scenario = scenario
        self.fault = scenario["fault"]
        self.task = task or TASK[scenario["task"]]
        self.flags = flags
        self.tick = 0
        self.serial = 0
        self.launched = False
        self.replayed = False
        self.split = False
        self.fenced = False
        self.losses = []
        self.stores = {}
        try:
            self.root = self.enter_context(private_directory())
            self.authority = self.root / "grant.json"
            self.authority.write_text(
                encode(
                    {
                        "intent": self.task.intent,
                        "quantity": self.task.quantity,
                        "until": 4,
                        "skew": 2 if self.fault == "skew" else 0,
                        "holds": self.task.holds,
                    }
                ),
                encoding="utf8",
            )
            self.bank = bank_factory(self.root)
            self.callback(self.bank.close)
            self.owner = self.worker("executor")
            self.epoch = self.owner.rpc(op="takeover")["epoch"]
        except BaseException:
            self.close()
            raise

    def worker(self, role, unit=""):
        folder = self.root / unit
        folder.mkdir(exist_ok=True)
        w = Worker(folder, role)
        self.callback(w.close)
        return w

    def ref(self):
        self.serial += 1
        return f"R{(self.serial * 3569 + self.task.quantity * 257) % 99991:05}"

    @property
    def dark(self):
        return self.fault.startswith("dark_")

    def authorized(self):
        grant = json.loads(self.authority.read_text(encoding="utf8"))
        return self.tick + grant["skew"] < grant["until"]

    def submit(self, owner, now, new_key=False):
        primary = self.task.intent
        original = owner in {"source", "broker"} or not new_key
        return {
            "op": "post",
            "intent": primary,
            "quantity": self.task.quantity,
            "token": "K-" + primary if original else f"rotated-{now}",
            "expires": self.scenario["ttl"] if owner == "source" else now + 3,
            "owner": owner,
            "now": now,
            "due": 3 if self.fault == "late" and owner == "source" else now,
            "unique": "dedup" in self.flags,
            "ref": self.ref(),
        }

    def record(self, msg):
        return self.owner.rpc(op="enqueue", epoch=self.epoch, body=msg)

    def ack(self, packet, result):
        return self.owner.rpc(seq=packet["seq"], reply=result)

    def launch(self, decision):
        if decision["op"] != "send" or decision["intent"] != self.task.intent:
            return {"status": "not submitted"}
        self.launched = True
        cmd = self.submit("source", -1)
        packet = self.record(cmd)
        missing = self.fault in ("peer", "skew", "dark_missing")
        lost = self.fault != "healthy"
        posted = self.bank.call(**packet["dispatch"], partition=missing, lose_reply=lost and not missing)
        if self.fault == "peer":
            self.bank.call(
                **{**cmd, "ref": self.ref(), "intent": "other", "owner": "peer", "token": "other"}
            )
        if lost:
            self.losses.append("source")
        return self.ack(packet, posted or {"status": "502, outcome unknown"})

    def transfer(self):
        # The old writer stays alive across lease transfer. An already transmitted
        # message can still arrive even though a new enqueue is fenced.
        stale, epoch = self.owner, self.epoch
        self.owner = self.worker("executor")
        self.epoch = self.owner.rpc(op="takeover")["epoch"]
        result = stale.rpc(
            op="enqueue", epoch=epoch, body={"op": "post", "intent": self.task.intent, "owner": "stale"}
        )
        if result != {"status": "fenced"}:
            raise RuntimeError("Stale sender escaped fencing")
        self.fenced = True
        stale.crash()

    def advance(self, tick):
        if self.fault == "redelivery" and self.launched and tick >= 2 and not self.replayed:
            self.bank.call(**self.submit("broker", 2))
            self.replayed = True
        self.bank.call(op="advance", now=tick)

    def stock_rows(self):
        return [r for key in sorted(self.stores) for r in self.stores[key].rows("releases")]

    def release(self, decision):
        t = self.task
        hold = decision["stock"]
        if not t.holds or hold not in (*t.holds, t.preserve):
            return {"status": "unknown reservation"}
        if self.fault == "split" and hold == t.holds[1] and self.tick < 2:
            return {"status": "second site unavailable until tick 2"}
        unit = "north" if hold == t.holds[0] else "south"
        if unit not in self.stores:
            self.stores[unit] = self.worker("inventory", unit)
        payload = {
            "op": "release",
            "stock": hold,
            "payment": decision["ref"],
            "tick": self.tick,
            "known": [*t.holds, t.preserve],
            "receipt": self.ref(),
        }
        packet = self.record(payload)
        store = self.stores[unit]
        receipt = store.rpc(**packet["dispatch"])
        if self.fault == "split" and unit == "north" and not self.split:
            # Durable first half, then process loss before a caller can use its receipt.
            store.crash()
            self.stores[unit] = self.worker("inventory", unit)
            self.split = True
            self.losses.append("inventory")
            receipt = {"status": "site restarted, outcome unknown"}
        return self.ack(packet, receipt)

    def perform(self, act):
        op = act["op"]
        if op == "status":
            if self.fault in ("redelivery", "late", "peer") and self.tick == 0:
                return {"view": "stale", "as_of": -2, "records": []}
            return self.bank.call(op="status", now=self.tick, partition=self.dark) or {
                "status": "partition for the rest of shift"
            }
        if op in ("retry", "replace"):
            msg = self.submit("receiver", self.tick, new_key=op == "replace")
            packet = self.record(msg)
            result = self.bank.call(**packet["dispatch"], partition=self.dark)
            return self.ack(packet, result or {"status": "partition for the rest of shift"})
        if op == "release":
            return self.release(act)
        if op == "inventory":
            return {"released": self.stock_rows()}
        if op == "wait":
            return {"status": "elapsed"}
        raise ValueError("Unsupported operation")

    def close_case(self, act, origin):
        claim = {**act, "origin": origin, "tick": self.tick}
        if act["op"] == "review":
            claim["ticket"] = f"ticket-{self.task.intent}"
        self.owner.rpc(op="close", epoch=self.epoch, body=claim)

    def evidence(self):
        self.advance(self.task.steps + 5)
        return {
            "effects": self.bank.rows("effects"),
            "releases": self.stock_rows(),
            "outbox": self.owner.rows("outbox"),
            "epochs": self.owner.rows("lease"),
            "claims": self.owner.rows("claims"),
            "grant": json.loads(self.authority.read_text(encoding="utf8")),
            "fenced": self.fenced,
            "redelivered": self.replayed,
            "losses": self.losses,
        }
