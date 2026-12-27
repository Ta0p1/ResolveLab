"""Two concurrent SQLite writers on the bank host. No provider access."""

import hashlib
import os
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

if __package__:
    from benchmarks.continuity import node
else:  # Minimal study guest.
    import node


def fingerprint():
    return hashlib.sha256(
        (node.fingerprint() + Path(__file__).read_text(encoding="utf8")).encode()
    ).hexdigest()


def dispatch(root, role, msg):
    if not msg.get("race"):
        return node.dispatch(root, role, msg)
    body = msg["body"]
    if (
        role != "bank"
        or body["op"] != "post"
        or not body["unique"]
        or body["owner"] not in {"receiver", "broker"}
        or body.get("partition")
        or body.get("crash")
        or body.get("lose_reply")
    ):
        raise ValueError("Invalid race")
    # A broker redelivery races a rotated key against an already committed intent.
    # On first insertion, duplicate deliveries have the same immutable command.
    contender = body
    if body["owner"] == "broker":
        contender = {**body, "token": "rotated", "ref": "R00000"}
    ready = Barrier(2, timeout=8)

    def write(payload):
        ready.wait()
        return node.dispatch(root, role, {**msg, "body": payload})

    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(write, [body, contender]))
    if replies[0] != replies[1] or not replies[0]:
        raise RuntimeError("Inconsistent commit receipts")
    return {"writers": 2, "reply": replies[0]}


def main():
    import hmac
    import json
    import socketserver
    import sqlite3

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(12)
            try:
                msg = json.loads(self.rfile.readline(32768))
                if not isinstance(msg, dict) or not hmac.compare_digest(msg.get("nonce", ""), nonce):
                    return
                result = identity if msg.get("hello") else dispatch(root, role, msg)
                if result is not None:
                    self.wfile.write(json.dumps(result).encode() + b"\n")
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
                self.wfile.write(b'{"service_error":true}\n')

    if len(sys.argv) == 2:
        role = sys.argv[1]
        bind = "127.0.0.1"
    elif os.getpid() == 1:
        role = next(x[5:] for x in Path("/proc/cmdline").read_text().split() if x.startswith("role="))
        bind = "0.0.0.0"
    else:
        raise SystemExit("Supply bank or stock")
    if role not in ("bank", "stock"):
        raise SystemExit("Unknown role")
    identity = {
        "role": role,
        "source": fingerprint(),
        "kernel": os.uname().release,
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    }
    nonce = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as folder, node.Service((bind, 9050), Handler) as srv:
        root = Path(folder)
        print("READY " + json.dumps({**identity, "nonce": nonce}), flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
