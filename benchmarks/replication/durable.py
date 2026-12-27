"""Disposable fault-drill bank. Run only on a private, isolated test network."""

import hashlib
import hmac
import json
import os
import re
import secrets
import socketserver
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier


def fingerprint():
    return hashlib.sha256(Path(__file__).read_text(encoding="utf8").encode()).hexdigest()


def transaction(dbfile, op, epoch, qty=0, barrier=None):
    with closing(sqlite3.connect(dbfile, timeout=10)) as db, db:
        # Also persist removal of the rollback journal after commit. A power
        # cut immediately after FULL returned lost a row on the test volume.
        db.execute("PRAGMA synchronous=EXTRA")
        if db.execute("PRAGMA synchronous").fetchone() != (3,) or db.execute(
            "PRAGMA journal_mode"
        ).fetchone() != ("delete",):
            raise RuntimeError("Need EXTRA with a DELETE rollback journal")
        if barrier:
            barrier.wait(timeout=8)
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY CHECK(id=1),epoch INTEGER)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS effects (intent TEXT PRIMARY KEY, amount INTEGER, receipt TEXT)"
        )
        current = db.execute("SELECT epoch FROM owner WHERE id=1").fetchone()
        actual = current[0] if current else 0
        if op == "transfer":
            if epoch != actual:
                return {"status": "fenced"}
            db.execute("INSERT OR REPLACE INTO owner VALUES(1,?)", (actual + 1,))
            return {"epoch": actual + 1}
        if op == "read":
            return {
                "epoch": actual,
                "rows": [list(x) for x in db.execute("SELECT * FROM effects ORDER BY intent")],
            }
        if op != "post" or type(qty) is not int or qty <= 0:
            raise ValueError("Unknown operation or invalid amount")
        if epoch != actual or not actual:
            return {"status": "fenced"}
        previous = db.execute("SELECT amount,receipt FROM effects WHERE intent='order'").fetchone()
        if previous:
            if previous[0] != qty:
                return {"status": "conflict"}
            return {"status": "replayed", "receipt": previous[1]}
        receipt = "R" + str(secrets.randbelow(90000) + 10000)
        db.execute("INSERT INTO effects VALUES('order',?,?)", (qty, receipt))
        return {"status": "posted", "receipt": receipt}


def dispatch(root, req):
    name = req["space"]
    if not re.fullmatch("[a-f0-9]{32}", name):
        raise ValueError("Bad namespace")
    path = root / (name + ".db")
    if req["op"] == "race":
        gate = Barrier(2)

        def send(epoch):
            return transaction(path, "post", epoch, 999 if epoch == 1 else 17, gate)

        with ThreadPoolExecutor(2) as pool:
            return {"replies": list(pool.map(send, (1, 2)))}
    return transaction(path, req["op"], req.get("epoch"), req.get("quantity"))


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(12)
        try:
            req = json.loads(self.rfile.readline(2048))
            if not hmac.compare_digest(req.get("nonce", ""), self.server.nonce):
                return
            reply = self.server.identity if req.get("hello") else dispatch(self.server.root, req)
            if req.get("delay") and reply.get("status") == "posted":
                # A second connection can observe the committed record before
                # this socket attempts to deliver the application receipt.
                time.sleep(2.5)
            self.wfile.write(json.dumps(reply).encode() + b"\n")
        except (ValueError, TypeError, OSError, KeyError, sqlite3.Error):
            return


class Service(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 32


def main():
    if os.getpid() == 1:
        root = Path("/ledger")
        if not root.is_mount():
            raise RuntimeError("Missing persistent volume")
        address = "0.0.0.0"
    else:
        root = Path(sys.argv[1]).resolve(strict=True)
        address = "127.0.0.1"
    with Service((address, 9051), Handler) as srv:
        srv.root = root
        srv.nonce = secrets.token_hex(32)
        srv.identity = {
            "role": "durable-bank",
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "source": fingerprint(),
        }
        print("READY " + json.dumps({**srv.identity, "nonce": srv.nonce}), flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
