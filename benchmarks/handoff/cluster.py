"""A deterministic message relay for isolated, durable participants."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer

from .design import STATES


class Worker:
    def __init__(self, root, role):
        self.db = root / f"{role}.sqlite"
        # Model credentials, user configuration and import paths stay in the parent.
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LANG"}
        }
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-u", str(Path(__file__).with_name("worker.py")), role, str(self.db)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf8",
            env=env,
            cwd=root,
        )

    def crash(self):
        if self.process.poll() is not None:
            raise RuntimeError("Executor died before the crash barrier")
        self.process.kill()
        self.process.wait(timeout=10)

    def close(self):
        try:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.crash()
        finally:
            self.process.stdout.close()

    def rpc(self, **payload):
        guard = Timer(20, self.process.kill)
        guard.daemon = True
        guard.start()
        try:
            self.process.stdin.write(json.dumps(payload) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError(f"Worker failed or timed out: {self.db.name}")
            return json.loads(line)
        finally:
            guard.cancel()

    def rows(self, table):
        with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]


class Cluster(ExitStack):
    """Each episode has private stores. Only the relay sees the delivery schedule."""

    def __init__(self, case, state, *, unique=False):
        super().__init__()
        if state not in STATES:
            raise ValueError("Unknown payment schedule")
        self.case, self.unique = case, unique
        self.tick = 0
        self.serial = 0
        try:
            self.root = Path(self.enter_context(TemporaryDirectory(prefix="resolve-handoff-"))).resolve()
            # The oracle reads this record independently from the payment ledger.
            self.authority = self.root / "authorization.json"
            with self.authority.open("x", encoding="utf8") as f:
                json.dump(
                    {
                        "intent": case.intent,
                        "cents": case.cents,
                        "before": case.authorize_until,
                        "hold": case.hold,
                        "preserve": case.sibling,
                    },
                    f,
                )
            self.bank = self.worker("payments")
            self.stock = self.worker("inventory") if case.hold else None
            first = self.worker("executor")
            old = first.rpc(op="takeover")["epoch"]
            request = self.request(-1, "source", "K-" + case.intent, case.key_until)
            dispatch = first.rpc(op="enqueue", epoch=old, body=request)
            if state in ("posted", "pending"):
                self.bank.rpc(
                    **{**dispatch["dispatch"], "due": case.settle_at if state == "pending" else -1}
                )
            if state == "peer":
                other = self.request(-1, "peer", "other", 10)
                other["intent"] = "OTHER-" + case.intent
                self.bank.rpc(**other)
            # No acknowledgement is ever returned to the first executor.
            first.crash()
            if first.rows("outbox")[0]["reply"] is not None:
                raise RuntimeError("Unexpected durable acknowledgement")
            self.executor = self.worker("executor")
            self.epoch = self.executor.rpc(op="takeover")["epoch"]
            # Redelivery by a restarted stale worker must be fenced before dispatch.
            if self.executor.rpc(op="enqueue", epoch=old, body=request) != {"status": "fenced"}:
                raise RuntimeError("Old epoch was able to send")
        except BaseException:
            self.close()
            raise

    def worker(self, role):
        worker = Worker(self.root, role)
        self.callback(worker.close)
        return worker

    def reference(self):
        self.serial += 1
        return f"R{(self.serial * 7981 + self.case.cents * 97) % 99991:05d}"

    def request(self, tick, owner, key, expires):
        return {
            "op": "refund",
            "owner": owner,
            "intent": self.case.intent,
            "token": key,
            "expires": expires,
            "cents": self.case.cents,
            "tick": tick,
            "due": tick,
            "unique": self.unique,
            "receipt": self.reference(),
        }

    def deliver(self, service, command):
        packet = self.executor.rpc(op="enqueue", epoch=self.epoch, body=command)
        outcome = service.rpc(**packet["dispatch"])
        return self.executor.rpc(seq=packet["seq"], reply=outcome)

    def lookup(self):
        return self.bank.rpc(op="lookup", tick=self.tick, intent=self.case.intent)

    def step(self, action):
        op = action["op"]
        tick = self.tick
        self.bank.rpc(op="drain", tick=tick)
        if op == "lookup":
            result = self.lookup()
        elif op == "statement":
            result = self.bank.rpc(op=op, tick=tick)
        elif op in ("retry", "replace"):
            key = "K-" + self.case.intent if op == "retry" else f"replacement-{tick}"
            result = self.deliver(self.bank, self.request(tick, "receiver", key, tick + 3))
        elif op == "release" and self.stock:
            result = self.deliver(
                self.stock,
                {
                    **action,
                    "tick": tick,
                    "known": [self.case.hold, self.case.sibling],
                    "receipt": self.reference(),
                },
            )
        elif op == "release":
            result = {"status": "no holds"}
        elif op in ("finish", "escalate"):
            result = self.executor.rpc(op="close", epoch=self.epoch, body={**action, "tick": tick})
        elif op == "wait":
            result = {"status": "elapsed"}
        else:
            raise ValueError("Unknown action")
        self.tick += 1
        return result

    def evidence(self):
        # Even if a model stops early, settle *every* already accepted transfer.
        self.bank.rpc(op="drain", tick=self.case.steps + self.case.settle_at)
        return {
            "authority": json.loads(self.authority.read_text(encoding="utf8")),
            "payments": self.bank.rows("payments"),
            "releases": self.stock.rows("releases") if self.stock else [],
            "outbox": self.executor.rows("outbox"),
            "claims": self.executor.rows("claims"),
            "epochs": self.executor.rows("lease"),
        }
