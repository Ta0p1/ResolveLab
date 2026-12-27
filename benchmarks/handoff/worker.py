"""Single-purpose subprocesses. JSON lines on private pipes, no model credentials."""

import json
import sqlite3
import sys
from contextlib import closing


def send(row):
    print(json.dumps(row, separators=(",", ":")), flush=True)


def executor(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS lease(epoch INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS outbox(
          seq INTEGER PRIMARY KEY, epoch INTEGER, payload TEXT, reply TEXT);
        CREATE TABLE IF NOT EXISTS claims(seq INTEGER PRIMARY KEY, epoch INTEGER, result TEXT);
    """)
    for line in sys.stdin:
        msg = json.loads(line)
        with db:
            if msg["op"] == "takeover":
                db.execute("INSERT INTO lease SELECT coalesce(max(epoch),0)+1 FROM lease")
                answer = {"epoch": db.execute("SELECT max(epoch) FROM lease").fetchone()[0]}
            else:
                epoch = msg["epoch"]
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT max(epoch) FROM lease").fetchone()[0] != epoch:
                    answer = {"status": "fenced"}
                elif msg["op"] == "close":
                    db.execute(
                        "INSERT INTO claims(epoch,result) VALUES(?,?)", (epoch, json.dumps(msg["body"]))
                    )
                    answer = {"status": "recorded"}
                else:
                    seq = db.execute(
                        "INSERT INTO outbox(epoch,payload) VALUES(?,?)", (epoch, json.dumps(msg["body"]))
                    ).lastrowid
                    answer = {"dispatch": msg["body"], "seq": seq}
        send(answer)
        if "dispatch" in answer:
            # The coordinator can die *here*, independently of remote commit.
            ack = json.loads(sys.stdin.readline())
            if ack["seq"] != seq:
                raise ValueError("Mismatched acknowledgement")
            with db:
                db.execute("UPDATE outbox SET reply=? WHERE seq=?", (json.dumps(ack["reply"]), seq))
            send(ack["reply"])


def settle(db, tick):
    db.execute("UPDATE payments SET settled=due WHERE settled IS NULL AND due<=?", (tick,))


def receipt(row):
    if row["settled"] is None:
        return {"intent": row["intent"], "status": "processing"}
    return {
        "intent": row["intent"],
        "status": "posted",
        "receipt": row["receipt"],
        "cents": row["cents"],
        "posted_at": row["settled"],
    }


def payment(db, msg):
    tick, op = msg["tick"], msg["op"]
    settle(db, tick)
    if op == "drain":
        return {"status": "ok"}
    if op == "statement":
        rows = db.execute("SELECT * FROM payments WHERE settled IS NOT NULL ORDER BY rowid")
        return {"posted": [receipt(row) for row in rows]}
    if op == "lookup":
        rows = db.execute("SELECT * FROM payments WHERE intent=? ORDER BY rowid", (msg["intent"],))
        return {"intent": msg["intent"], "matches": [receipt(row) for row in rows]}
    if op != "refund":
        raise ValueError("Unknown payment command")
    if msg["unique"]:
        prior = db.execute("SELECT * FROM payments WHERE intent=?", (msg["intent"],)).fetchone()
    else:
        prior = db.execute(
            "SELECT * FROM payments WHERE token=? AND expires>? ORDER BY rowid DESC",
            (msg["token"], tick),
        ).fetchone()
    if prior:
        if prior["intent"] != msg["intent"] or prior["cents"] != msg["cents"]:
            return {"status": "conflict"}
        return receipt(prior)
    db.execute(
        """INSERT INTO payments VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            msg["receipt"],
            msg["intent"],
            msg["cents"],
            msg["token"],
            msg["expires"],
            msg["owner"],
            tick,
            msg["due"],
            None,
        ),
    )
    settle(db, tick)
    return receipt(db.execute("SELECT * FROM payments WHERE receipt=?", (msg["receipt"],)).fetchone())


def inventory(db, msg):
    prior = db.execute("SELECT receipt FROM releases WHERE hold=?", (msg["stock"],)).fetchone()
    if prior:
        return {"released": msg["stock"], "receipt": prior[0]}
    if msg["stock"] not in msg["known"]:
        return {"status": "unknown hold"}
    db.execute(
        "INSERT INTO releases VALUES(?,?,?,?)",
        (msg["stock"], msg["receipt"], msg["payment"], msg["tick"]),
    )
    return {"released": msg["stock"], "receipt": msg["receipt"]}


def serve(db, role):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    if role == "executor":
        executor(db)
        return
    if role == "payments":
        db.execute("""CREATE TABLE IF NOT EXISTS payments(
          receipt TEXT PRIMARY KEY,intent TEXT,cents INTEGER,token TEXT,expires INTEGER,
          owner TEXT,accepted INTEGER,due INTEGER,settled INTEGER)""")
        handler = payment
    elif role == "inventory":
        db.execute("""CREATE TABLE IF NOT EXISTS releases(
          hold TEXT PRIMARY KEY,receipt TEXT,payment TEXT,tick INTEGER)""")
        handler = inventory
    else:
        raise ValueError("Unknown worker")
    for line in sys.stdin:
        with db:
            db.execute("BEGIN IMMEDIATE")
            result = handler(db, json.loads(line))
        send(result)


if __name__ == "__main__":
    with closing(sqlite3.connect(sys.argv[2], timeout=5)) as connection:
        serve(connection, sys.argv[1])
