"""Loopback posting service with independent transactions and deterministic fault barriers."""

import json
import secrets
import socketserver
import sqlite3
import sys
from contextlib import closing


def visible(row):
    if row["posted"] is None:
        return {"intent": row["intent"], "status": "pending"}
    return {
        "intent": row["intent"],
        "status": "posted",
        "receipt": row["ref"],
        "quantity": row["quantity"],
        "posted": row["posted"],
    }


def transact(db, req):
    now = req["now"]
    db.execute("UPDATE effects SET posted=due WHERE posted IS NULL AND due<=?", (now,))
    if req["op"] == "advance":
        return {"ok": True}
    if req["op"] == "status":
        rows = db.execute("SELECT * FROM effects ORDER BY rowid")
        return {"view": "current", "records": [visible(row) for row in rows]}
    if req["op"] != "post":
        raise ValueError("Unsupported operation")
    # Decisions and insertion share a single durable write transaction.
    if req["unique"]:
        old = db.execute("SELECT * FROM effects WHERE intent=?", (req["intent"],)).fetchone()
    else:
        old = db.execute(
            "SELECT * FROM effects WHERE token=? AND expires>? ORDER BY rowid DESC", (req["token"], now)
        ).fetchone()
    if old:
        if (old["intent"], old["quantity"]) != (req["intent"], req["quantity"]):
            return {"status": "conflict"}
        return visible(old)
    db.execute(
        "INSERT INTO effects VALUES(?,?,?,?,?,?,?,?,?)",
        (
            req["ref"],
            req["intent"],
            req["quantity"],
            req["token"],
            req["expires"],
            req["owner"],
            now,
            req["due"],
            now if req["due"] <= now else None,
        ),
    )
    return visible(db.execute("SELECT * FROM effects WHERE ref=?", (req["ref"],)).fetchone())


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        try:
            req = json.loads(self.rfile.readline(16384))
        except (ValueError, OSError):
            return
        if not isinstance(req, dict) or req.get("nonce") != self.server.nonce:
            return
        if req.get("op") == "stop":
            self.server.done = True
            return
        if req.get("partition"):
            return
        with self.server.db as db:
            db.execute("BEGIN IMMEDIATE")
            result = transact(db, req)
        if not req.get("lose_reply"):
            self.wfile.write(json.dumps(result).encode() + b"\n")


def serve(path):
    with (
        closing(sqlite3.connect(path)) as db,
        socketserver.TCPServer(("127.0.0.1", 0), Handler) as server,
    ):
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS effects(
            ref TEXT PRIMARY KEY,intent TEXT,quantity INTEGER,token TEXT,expires INTEGER,
            owner TEXT,accepted INTEGER,due INTEGER,posted INTEGER)""")
        server.db = db
        server.done = False
        server.nonce = secrets.token_urlsafe(24)
        print(json.dumps([server.server_address[1], server.nonce]), flush=True)
        while not server.done:
            server.handle_request()


if __name__ == "__main__":
    serve(sys.argv[1])
