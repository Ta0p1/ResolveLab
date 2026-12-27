"""Interrupt only a study guest's data NIC, never the host network.

Run separately from inference, with exclusive access to the two disposable
QEMU instances. The independent QMP control link stays up during the test.
"""

import argparse
import json
import secrets
import socket
import time
from pathlib import Path

from resolvelab.evaluation import write_report

from .network import Remote, connect, rpc


def link(control, enabled):
    with (
        socket.create_connection(("127.0.0.1", control["port"]), timeout=5) as conn,
        conn.makefile("rb") as stream,
    ):
        if "QMP" not in json.loads(stream.readline(65536)):
            raise ValueError("Expected QEMU control channel")
        for cmd in [
            {"execute": "qmp_capabilities"},
            {"execute": "set_link", "arguments": {"name": control["nic"], "up": enabled}},
        ]:
            conn.sendall(json.dumps(cmd).encode() + b"\n")
            while True:
                msg = json.loads(stream.readline(65536))
                if "event" not in msg:
                    break
            if "return" not in msg:
                raise RuntimeError("Failed to set the guest link")


def hello(peer):
    return rpc(peer, {"hello": True}, timeout=2)


def exercise(role, peers, identities, controller):
    other = "stock" if role == "bank" else "bank"
    peer = peers[role]
    store = Remote(peer, secrets.token_hex(16), "bank" if role == "bank" else "north")
    if role == "bank":
        store.call(
            op="post",
            now=0,
            unique=True,
            ref="R100",
            intent="probe",
            quantity=1,
            token="K",
            expires=2,
            owner="source",
            due=0,
        )
        table = "effects"
    else:
        store.call(op="release", stock="A", known=["A"], payment="R100", receipt="R200", tick=1)
        table = "releases"
    rows = store.rows(table)
    if len(rows) != 1:
        raise ValueError("No committed probe")
    try:
        link(controller, False)
        time.sleep(0.25)
        try:
            hello(peer)
        except (ConnectionError, TimeoutError):
            pass
        else:
            raise RuntimeError("Guest still responsive after disconnection")
        if hello(peers[other]) != identities[other]:
            raise RuntimeError("The peer did not remain healthy")
    finally:
        link(controller, True)
    for _ in range(10):
        try:
            if hello(peer) != identities[role]:
                raise ValueError("Guest changed")
            break
        except (ConnectionError, TimeoutError):
            time.sleep(0.25)
    else:
        raise RuntimeError("No recovery")
    if store.rows(table) != rows:
        raise ValueError("Committed probe did not survive")
    store.close()
    return {"role": role, "cut": True, "peer_healthy": True, "same_boot": True, "retained": len(rows)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("nodes", type=Path)
    p.add_argument("controls", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    peers, identities = connect(args.nodes)
    controls = json.loads(args.controls.read_text(encoding="utf8"))
    if controls["bank"]["port"] == controls["stock"]["port"]:
        p.error("Separate control sockets required")
    checks = [exercise(k, peers, identities, controls[k]) for k in ("bank", "stock")]
    write_report(args.output, {"nodes": identities, "tests": checks})
    print("Both isolated links recovered, committed effects retained.")


if __name__ == "__main__":
    main()
