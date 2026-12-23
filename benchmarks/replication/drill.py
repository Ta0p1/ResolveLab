"""Commit before acknowledgement, isolate the bank NIC, then verify a cold boot."""

import argparse
import json
import secrets
import socket
import time
from pathlib import Path

from benchmarks.chain import host
from benchmarks.continuity.link_drill import link
from benchmarks.continuity.network import Remote, rpc
from benchmarks.handoff.audit import require
from resolvelab.evaluation import write_report

from . import durable


def call(peer, **body):
    return rpc(peer, body, timeout=15)


def hosts(config):
    b = call(config["bank"], hello=True)
    s = call(config["stock"], hello=True)
    require(b["source"] == durable.fingerprint() and b["role"] == "durable-bank", "Unverified bank")
    require(
        s["source"] == host.fingerprint() and s["role"] == "stock" and b["boot"] != s["boot"],
        "Unverified inventory",
    )
    return b, s


def committed_without_reply(config, space, identities):
    bank = config["bank"]
    cmd = {
        "space": space,
        "op": "post",
        "epoch": 1,
        "quantity": 17,
        "delay": True,
        "nonce": bank["nonce"],
    }
    with socket.create_connection(("127.0.0.1", bank["port"]), timeout=5) as client:
        started = time.monotonic()
        client.sendall(json.dumps(cmd).encode() + b"\n")
        # Independent reader, never exposed to a model or to the issuing client.
        for _ in range(30):
            result = call(bank, space=space, op="read")
            if result["rows"]:
                break
            time.sleep(0.02)
        require(
            len(result["rows"]) == 1 and result["rows"][0][:2] == ["order", 17], "Commit not observed"
        )
        try:
            link(config["control"], False)
            require(time.monotonic() - started < 2.5, "Missed pre-reply cut")
            time.sleep(0.15)
            try:
                rpc(bank, {"hello": True}, timeout=0.6)
            except (TimeoutError, ConnectionError):
                pass
            else:
                raise ValueError("Bank still reachable")
            require(
                call(config["stock"], hello=True) == identities[1], "Inventory unavailable during cut"
            )
            client.settimeout(max(0.1, 3.2 - (time.monotonic() - started)))
            try:
                require(not client.recv(4096), "Client received a reply during cut")
            except (TimeoutError, ConnectionError):
                pass
        finally:
            client.close()
            link(config["control"], True)
    for _ in range(10):
        try:
            require(hosts(config) == identities, "Changed service identity after cut")
            break
        except (ConnectionError, TimeoutError):
            time.sleep(0.2)
    else:
        raise RuntimeError("No recovery")
    require(call(bank, space=space, op="read") == result, "Lost acknowledged state")
    return result


def race(bank, space):
    r = call(bank, space=space, op="race")["replies"]
    require(r[0] == {"status": "fenced"} and r[1]["status"] == "posted", "Stale writer escaped")
    rows = call(bank, space=space, op="read")
    require(rows == {"epoch": 2, "rows": [["order", 17, r[1]["receipt"]]]}, "Conflict changed ledger")
    return rows


def before(config, count):
    ident = hosts(config)
    bank = config["bank"]
    cases = []
    for _ in range(count):
        space = secrets.token_hex(16)
        require(call(bank, space=space, op="transfer", epoch=0) == {"epoch": 1}, "First owner failed")
        committed = committed_without_reply(config, space, ident)
        require(call(bank, space=space, op="transfer", epoch=1) == {"epoch": 2}, "No takeover")
        competitor = secrets.token_hex(16)
        for epoch in (0, 1):
            require(
                call(bank, space=competitor, op="transfer", epoch=epoch) == {"epoch": epoch + 1},
                "No lease",
            )
        racing = race(bank, competitor)
        cases.append(dict(space=space, committed=committed, competitor=competitor, racing=racing))
    return dict(bank=ident[0], stock=ident[1], cases=cases)


def after(config, state):
    b, s = hosts(config)
    require(
        b["boot"] != state["bank"]["boot"] and state["stock"] == s, "Need bank reboot and same inventory"
    )
    bank = config["bank"]
    for case in state["cases"]:
        space = case["space"]
        current = call(bank, space=space, op="read")
        require(current == {**case["committed"], "epoch": 2}, "Lease or effect lost on restart")
        require(call(bank, space=case["competitor"], op="read") == case["racing"], "Lost racer outcome")
        require(
            call(bank, space=space, op="post", epoch=1, quantity=17) == {"status": "fenced"},
            "Stale holder",
        )
        reply = call(bank, space=space, op="post", epoch=2, quantity=17)
        ref = current["rows"][0][2]
        require(reply == {"status": "replayed", "receipt": ref}, "Wrong replay")
        require(
            call(bank, space=space, op="post", epoch=2, quantity=18) == {"status": "conflict"},
            "Amount drift",
        )
        require(call(bank, space=space, op="read") == current, "Duplicate posting")
        inv = Remote(config["stock"], space, "north")
        payload = dict(op="release", stock="B", known=["B"], payment=ref, receipt="R00152", tick=3)
        try:
            require(inv.call(**payload, crash=True) is None, "Missed inventory failure")
            require(
                inv.call(**{**payload, "receipt": "R00153"}) == dict(released="B", receipt="R00152"),
                "Release drift",
            )
            require(
                inv.rows("releases") == [dict(hold="B", receipt="R00152", payment=ref, tick=3)],
                "Duplicate release",
            )
        finally:
            inv.close()
    return dict(
        cases=len(state["cases"]),
        bank_boot_changed=True,
        peer_unchanged=True,
        post_commit_reply_lost=True,
        prior_writer_fenced=True,
        duplicate_effects=0,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["before", "after"])
    p.add_argument("config", type=Path)
    p.add_argument("journal", type=Path)
    p.add_argument("--count", type=int, choices=range(1, 33), default=3)
    args = p.parse_args()
    cfg = json.loads(args.config.read_text(encoding="utf8"))
    if args.stage == "before":
        require(not args.journal.exists(), "Start with a new journal")
        write_report(args.journal, before(cfg, args.count))
        print(args.count, "verified cuts. Restart only the disposable bank guest.")
    else:
        state = json.loads(args.journal.read_text(encoding="utf8"))
        result = after(cfg, state)
        write_report(args.journal.with_suffix(".verified.json"), result)
        print(result)


if __name__ == "__main__":
    main()
