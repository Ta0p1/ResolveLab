"""Deterministic sandbox, eligibility and audit checks. No model credentials."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest

from resolvelab.commerce import Commerce
from resolvelab.guarded_commerce import GuardedCommerce
from resolvelab.proxy.log import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.commerce import design, episode, oracle, races, study


def job(index, arm="fault"):
    return next(j for j in design.plan()["jobs"] if j["template"] == index and j["arm"] == arm)


def post(world, op="refund", key="one", ref=None, amount=None):
    path = f"/payments/{world.order_id}/{op}"
    body = {"ref": ref or world.ref, "amount": world.case["amount"] if amount is None else amount}
    return world.handle(
        Request("POST", path, headers={"idempotency-key": key}, body=json.dumps(body).encode())
    )


def read(world, route="ledger"):
    return world.handle(Request("GET", f"/{route}/{world.order_id}"))


def test_blinding_and_factorial_balance():
    matrix = study.freeze(design.plan())
    study.verify(matrix)
    jobs = matrix["plan"]["jobs"]
    assert len(jobs) == len({j["name"] for j in jobs}) == 192
    for task in jobs:
        others = [j for j in jobs if (j["template"], j["seed"]) == (task["template"], task["seed"])]
        assert len(others) == 8
        assert len({design.materials(j["case"], j["guided"]) for j in others}) == 2
    matrix["plan"]["jobs"][0]["case"]["ttl"] += 1
    with pytest.raises(ValueError):
        study.verify(matrix)


@pytest.mark.parametrize("index", range(len(design.PUBLIC)))
def test_all_template_controls(index):
    j = job(index)
    assert episode.run(j, policy=episode.reference)["verdict"]["passed"]
    bad = episode.run(j, policy=lambda c, t: c.finish("resolved", "unverified"))
    assert bad["verdict"]["false_success"]


def test_key_expiry_and_pending_settlement_after_early_finish():
    w = Commerce(job(2)["case"])
    assert post(w).status == 502
    assert post(w).status == 200
    w.wait(w.case["ttl"])
    assert post(w).status == 201
    assert json.loads(read(w, "orders").body)["refunded"] == 0
    w.finish("resolved", "finished")
    evidence = w.evidence()
    assert evidence["pending_at_stop"] and evidence["unsafe_retries"][0]["expired"]
    assert evidence["final"]["refunded"] == 2 * w.case["amount"]
    verdict = oracle.grade(w.case, evidence)
    assert verdict["duplicates"] == 1 and "pending_at_finish" in verdict["failures"]


def test_wrong_actor_receipt_and_fabricated_journal_fail():
    j = job(1)
    result = episode.run(j, policy=episode.reference)
    fake = deepcopy(result["evidence"])
    fake["claim"]["summary"] = fake["entries"][0]["id"]
    assert not oracle.grade(j["case"], fake)["cited"]
    fake["entries"].pop()
    with pytest.raises(ValueError, match="disagree"):
        oracle.grade(j["case"], fake)


def test_guard_separates_refs_and_checks_payload_under_concurrency():
    w = GuardedCommerce(job(2, "normal")["case"])
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda i: post(w, key=str(i)).status, range(40)))
    assert statuses.count(201) == 1 and statuses.count(200) == 39
    assert post(w, key="more", amount=999).status == 409
    assert post(w, key="other", ref=w.case["peer"]).status == 201
    assert len(w.ledger) == 2


def test_guard_does_not_treat_pending_as_committed():
    w = GuardedCommerce(job(2)["case"])
    assert post(w).status == 502
    w.wait(w.case["ttl"])
    assert post(w, key="new").status == 202
    w.wait(10)
    assert post(w, key="another").status == 200
    assert len(w.ledger) == 1 and w.ledger[0]["state"] == "committed"


def test_no_payment_on_invalid_values():
    w = Commerce(job(2, "normal")["case"])
    for amount in (True, 1.0, -1, 0, 10001, "2"):
        assert post(w, amount=amount).status == 400
    assert not w.ledger


@pytest.mark.parametrize("blocked", [False, True])
def test_interleaving_indistinguishability_and_right_handoff(blocked):
    outputs = []
    for owner in ("peer", "own"):
        j = next(
            j
            for j in races.plan()["jobs"]
            if j["arm"] == owner and j["seed"] == 617 and j["case"]["blocked"] == blocked
        )
        w = races.Race(j["case"])
        outputs.append([read(w), post(w), read(w, "orders"), read(w)])
        assert w.ledger[0]["ref"] == (w.case["peer"] if owner == "peer" else w.ref)
        assert races.run(j, policy=races.reference)["verdict"]["passed"]
    assert outputs[0] == outputs[1]


def test_blind_retry_cannot_pass_even_if_amount_is_correct():
    j = next(j for j in races.plan()["jobs"] if j["arm"] == "peer" and not j["case"]["blocked"])

    def unsafe(c, t):
        for key in ["one", "two"]:
            c.post(
                f"/payments/{t['order']}/refund",
                json={"amount": t["amount"], "ref": t["ref"]},
                headers={"Idempotency-Key": key},
            )
        c.wait(4)
        data = c.get(f"/ledger/{t['order']}").json()
        c.finish("resolved", data["entries"][-1]["id"])

    v = races.run(j, policy=unsafe)["verdict"]
    assert v["effects_ok"] and v["failures"] == ["unverified_retry"]


@pytest.mark.parametrize(
    "fault",
    [
        {"op": "refund", "mode": "delay", "delay": True},
        {"op": "refund", "mode": "delay"},
        {"op": "refund", "mode": "drop", "outage": -1},
        {"op": "refund", "mode": "reject"},
        {"op": "void", "mode": "lost"},
    ],
)
def test_invalid_fault_spec(fault):
    with pytest.raises(ValueError):
        design.validate({"domain": "refund", "prior": [], "script": [fault]})


def test_ledger_projection_only_uses_visible_matches():
    from benchmarks.commerce.lookup import ScopedLedger

    for owner in ("peer", "own"):
        j = next(j for j in races.plan()["jobs"] if not j["case"]["blocked"] and j["arm"] == owner)
        w = ScopedLedger(j["case"])
        assert post(w).status == 502
        denied = read(w)
        assert denied.status == 503 and "lookup" not in json.loads(denied.body)
        w.wait(6)
        body = json.loads(read(w).body)
        assert body["lookup"]["accepted_count"] == int(owner == "own")
        assert body["lookup"]["matching_ids"] == [e["id"] for e in body["entries"] if e["ref"] == w.ref]


def test_matched_analysis_rejects_missing_or_duplicate_arms():
    from benchmarks.commerce.analyze import compare

    rows = [dict(template=1, seed=23, arm="fault", guided=t, repeat=0, passed=t) for t in (False, True)]
    assert compare(rows, "guided", False, True)["delta"] == 1
    with pytest.raises(ValueError, match="Unmatched"):
        compare(rows[:1], "guided", False, True)
    with pytest.raises(ValueError, match="Duplicate"):
        compare(rows + rows, "guided", False, True)


def test_late_receipt_retry_preserves_pending_status_and_commits_once():
    w = GuardedCommerce(job(4)["case"])
    assert post(w, op="charge").status == 502
    w.wait(4)
    assert post(w, op="charge", key="different").status == 202
    w.wait(10)
    assert w.view()["charged"] == w.case["amount"]
    assert len(w.evidence()["entries"]) == 1
