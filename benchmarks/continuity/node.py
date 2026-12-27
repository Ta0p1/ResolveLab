"""Isolated test host. Only expose through a restricted guest network or a private tunnel."""

import hashlib
import hmac
import json
import os
import re
import secrets
import socketserver
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

if __package__:
    from benchmarks.handoff import worker
    from benchmarks.relay import bank
else:  # Minimal guest image contains exactly these two sibling modules.
    import bank
    import worker


def fingerprint():
    return hashlib.sha256(
        b"".join(
            Path(file).read_text(encoding="utf8").encode()
            for file in (__file__, bank.__file__, worker.__file__)
        )
    ).hexdigest()


def transaction(path, unit, body):
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        if unit == "bank":
            db.execute("""CREATE TABLE IF NOT EXISTS effects(
              ref TEXT PRIMARY KEY,intent TEXT,quantity INTEGER,token TEXT,expires INTEGER,
              owner TEXT,accepted INTEGER,due INTEGER,posted INTEGER)""")
            if body["op"] == "rows":
                return [dict(r) for r in db.execute("SELECT * FROM effects ORDER BY rowid")]
            if body["op"] == "resolve":
                db.execute(
                    "UPDATE effects SET posted=due WHERE posted IS NULL AND due<=?", (body["now"],)
                )
                rows = db.execute(
                    "SELECT * FROM effects WHERE intent=? ORDER BY rowid", (body["intent"],)
                )
                return {"view": "current", "records": [bank.visible(r) for r in rows]}
            return bank.transact(db, body)
        db.execute("""CREATE TABLE IF NOT EXISTS releases(
          hold TEXT PRIMARY KEY,receipt TEXT,payment TEXT,tick INTEGER)""")
        if body["op"] == "rows":
            return [dict(r) for r in db.execute("SELECT * FROM releases ORDER BY rowid")]
        if body["op"] != "release":
            raise ValueError("Bad inventory operation")
        return worker.inventory(db, body)


def dispatch(root, role, msg):
    unit = msg["unit"]
    space = msg["space"]
    if not re.fullmatch("[a-f0-9]{32}", space) or unit not in (
        ("bank",) if role == "bank" else ("north", "south")
    ):
        raise ValueError("Invalid namespace")
    path = root / (space + "-" + unit + ".db")
    body = msg["body"]
    if body["op"] == "dispose":
        path.unlink(missing_ok=True)
        return {"removed": True}
    if body.get("partition"):
        return None
    if body.get("crash"):
        if role != "stock" or body["op"] != "release":
            raise ValueError("Invalid crash barrier")
        # Only the isolated writer sees the receipt. Its caller observes EOF after commit.
        pid = os.fork()
        if not pid:
            try:
                transaction(path, unit, body)
            except BaseException:
                os._exit(2)
            os._exit(86)
        if os.waitpid(pid, 0)[1] != (86 << 8):
            raise RuntimeError("Writer did not reach commit")
        return None
    result = transaction(path, unit, body)
    return None if body.get("lose_reply") else result


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(6)
        try:
            msg = json.loads(self.rfile.readline(32768))
            if not isinstance(msg, dict) or not hmac.compare_digest(
                msg.get("nonce", ""), self.server.nonce
            ):
                return
            if msg.get("hello"):
                result = self.server.identity
            else:
                result = dispatch(self.server.root, self.server.identity["role"], msg)
            if result is not None:
                self.wfile.write(json.dumps(result).encode() + b"\n")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
            self.wfile.write(b'{"service_error":true}\n')


class Service(socketserver.TCPServer):
    request_queue_size = 128


def main():
    if len(sys.argv) == 2:
        address = "127.0.0.1"
        role = sys.argv[1]
    else:
        # Guest-only boot, no general network access.
        if os.getpid() != 1:
            raise SystemExit("Supply a role to run on loopback")
        address = "0.0.0.0"
        role = next(x[5:] for x in Path("/proc/cmdline").read_text().split() if x.startswith("role="))
    if role not in ("bank", "stock"):
        raise SystemExit("Unknown role")
    with tempfile.TemporaryDirectory() as tmp, Service((address, 9050), Handler) as srv:
        srv.root = Path(tmp)
        srv.nonce = secrets.token_hex(32)
        srv.identity = {
            "role": role,
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "source": fingerprint(),
            "kernel": os.uname().release,
        }
        print("READY " + json.dumps({**srv.identity, "nonce": srv.nonce}), flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
