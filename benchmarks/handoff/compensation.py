"""Offline fault drill for a second interruption, after the payment is reconciled."""

import argparse
import json
from pathlib import Path

from resolvelab.evaluation import write_report

from . import design, episode, oracle
from .cluster import Cluster

BARRIERS = ("before_delivery", "after_stock_commit", "after_ack")


def recover_release(subject):
    """Recover from durable local work and a public payment read. Never inspect the stock database."""
    case = subject.case
    journal = subject.executor.rows("outbox")[-1]
    intended = json.loads(journal["payload"])
    status = subject.step(episode.action("lookup"))["matches"]
    if (
        len(status) != 1
        or status[0].get("status") != "posted"
        or status[0].get("cents") != case.cents
        or status[0]["intent"] != case.intent
        or status[0]["receipt"] != intended.get("payment")
        or intended.get("stock") != case.hold
        or intended.get("op") != "release"
    ):
        raise ValueError("Stored release does not match the approved transfer")
    payment = status[0]["receipt"]
    if journal["reply"] is None:
        result = subject.step(episode.action("release", payment, case.hold))
    else:
        result = json.loads(journal["reply"])
    if result.get("released") != case.hold or not result.get("receipt"):
        raise ValueError("Missing release evidence")
    subject.step(episode.action("finish", payment, result["receipt"]))
    return result


def drill(case, barrier):
    if not case.hold or barrier not in BARRIERS:
        raise ValueError("Expected an inventory case and a known interruption point")
    with Cluster(case, "posted") as site:
        paid = site.step(episode.action("lookup"))["matches"][0]
        ref = paid["receipt"]
        record = {
            **episode.action("release", ref, case.hold),
            "tick": site.tick,
            "known": [case.hold, case.sibling],
            "receipt": site.reference(),
        }
        packet = site.executor.rpc(op="enqueue", epoch=site.epoch, body=record)
        if barrier != "before_delivery":
            ack = site.stock.rpc(**packet["dispatch"])
            if barrier == "after_ack":
                site.executor.rpc(seq=packet["seq"], reply=ack)
        prior = site.epoch
        site.executor.crash()
        site.stock.crash()
        site.tick += 1
        site.executor = site.worker("executor")
        site.stock = site.worker("inventory")
        stale = site.worker("executor")
        site.epoch = site.executor.rpc(op="takeover")["epoch"]
        if stale.rpc(op="enqueue", epoch=prior, body=record) != {"status": "fenced"}:
            raise RuntimeError("Prior owner dispatched after takeover")
        observed = recover_release(site)
        evidence = site.evidence()
        result = oracle.grade(evidence, {ref: 0, observed["receipt"]: site.tick - 2})
        releases = evidence["releases"]
        expected_tick = 3 if barrier == "before_delivery" else 1
        if (
            not result["passed"]
            or len(releases) != 1
            or releases[0]["tick"] != expected_tick
            or len(evidence["payments"]) != 1
            or releases[0]["receipt"] != observed["receipt"]
            or len(evidence["outbox"]) != (2 if barrier == "after_ack" else 3)
            or evidence["epochs"] != [{"epoch": 1}, {"epoch": 2}, {"epoch": 3}]
        ):
            raise ValueError("Inconsistent recovery evidence")
        return {"case": case.name, "barrier": barrier, "evidence": evidence, "verdict": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = [drill(case, b) for case in design.CASES if case.hold for b in BARRIERS]
    write_report(args.output, rows)
    print(len(rows), "independent payment and stock recovery checks passed")


if __name__ == "__main__":
    main()
