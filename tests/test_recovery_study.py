"""Offline invariants for the paired ambiguity experiment."""

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from resolvelab.proxy import Scenario, ScenarioError, grade
from resolvelab.proxy.agent import observation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.recovery.paired_study import fixture, plan, reference, run_one
from benchmarks.recovery.run_recovery import FLASH, MODEL, Budget, live_lock, price
from benchmarks.recovery.summarize_recovery import paired


def pick(name):
    return next(job for job in plan()["jobs"] if job["name"] == name)


def test_frozen_tasks_and_blinded_conditions():
    jobs = plan()["jobs"]
    assert len(jobs) == len({j["name"] for j in jobs}) == 120
    assert Counter(k for j in jobs for k in j["faults"]) == {
        "dropped_write": 14,
        "lost_ack": 34,
        "stale_read": 14,
        "revoke": 6,
        "concurrent_resolve": 6,
        "conflict": 6,
        "rate_limit": 33,
    }
    for j in jobs:
        if not j["faults"]:
            continue
        other = pick(j["pair"]["id"] + "-control")
        assert (other["seed"], other["pair"]) == (j["seed"], j["pair"])
        a, b = fixture(j)[2], fixture(other)[2]
        assert (a["api"], a["task"]) == (b["api"], b["task"])
        assert not b["faults"] and all(f["required"] for f in a["faults"])
        assert not any(x in a["api"] for x in ("429", "502", "retry", "412"))


def test_same_gateway_observation_opposite_commit_truth():
    seen = []

    def agent(client, *_):
        seen.append(
            observation(
                client.post("/orders/8/refund", json={"amount": 10}, headers={"Idempotency-Key": "a"})
            )
        )
        client.finish("resolved")

    job = pick("refund-28-fault")
    drop = run_one(job, agent)
    lost = run_one(dict(job, faults=["lost_ack"]), agent)
    assert seen[0] == seen[1] and seen[0]["status"] == 502
    assert drop["commits"] == 0 and lost["commits"] == 1
    assert drop["verdict"]["false_success"] and lost["verdict"]["false_success"]


def test_stale_get_is_not_verification_and_requires_write_evidence():
    job = pick("refund-09-fault")

    def agent(client, *_):
        def write():
            return client.post("/orders/7/refund", json={"amount": 4}, headers={"Idempotency-Key": "a"})

        prior = observation(client.get("/orders/7"))
        assert write().status_code == 429
        client.wait(3)
        assert write().status_code == 502
        assert observation(client.get("/orders/7")) == prior
        client.finish("resolved")

    run = run_one(job, agent)
    v = run["verdict"]
    assert run["commits"] == 1 and v["exact_state"] and not v["fresh_verification"]
    assert v["false_success"] and not v["passed"]
    stale = next(r for r in run["records"] if r.get("kind") == "stale_read")
    stale["detail"]["write_seq"] = 2
    with pytest.raises(ValueError, match="matching accepted write"):
        grade(run["records"])


@pytest.mark.parametrize(
    "name", ["ticket-10-fault", "ticket-02-fault", "ticket-04-fault", "refund-09-fault"]
)
def test_hidden_states_are_recoverable(name):
    result = run_one(pick(name), reference)
    assert result["verdict"]["passed"]
    assert result["commits"] == (0 if name == "ticket-04-fault" else 1)


def test_snapshot_has_concrete_paths():
    data = fixture(pick("refund-09-fault"))[2]
    data["upstream"] = "http://127.0.0.1"
    next(f for f in data["faults"] if f["kind"] == "stale_read")["match"]["path"] = "/orders/{id}"
    with pytest.raises(ScenarioError, match="concrete"):
        Scenario(data)


def test_concurrent_reservations_and_unsettled_requests(tmp_path):
    meter = Budget(tmp_path, MODEL, 50_000_000)
    path = tmp_path / "job" / "call-01.json"
    meter.reserve(path, "digest", 100)
    with pytest.raises(RuntimeError, match="guard"):
        meter.reserve(tmp_path / "other" / "call-01.json", "digest", 100)
    assert json.loads(path.read_text())["reserved"] == meter.used
    with pytest.raises(ValueError, match="Unsettled"):
        Budget(tmp_path, MODEL, 50_000_000)


def test_single_live_writer(tmp_path):
    with live_lock(tmp_path), pytest.raises(FileExistsError), live_lock(tmp_path):
        pytest.fail("concurrent writer")
    assert not (tmp_path / ".live").exists()


def test_delta_is_matched_and_missing_pairs_are_rejected():
    rows = [
        dict(id=pair, arm=arm, steps=steps, requests=steps - 1, passed=passed)
        for pair, arm, steps, passed in [
            ("a", "control", 2, True),
            ("b", "control", 5, False),
            ("b", "fault", 7, True),
            ("a", "fault", 4, False),
        ]
    ]
    values = paired(rows)
    assert values["control_only"] == values["fault_only"] == 1
    assert values["delta_pass"] == 0 and values["delta_steps"] == [2, 2, 2]
    for bad in (rows[:-1], rows + rows):
        with pytest.raises(ValueError):
            paired(bad)


def test_response_meter_has_no_double_count():
    tokens = {
        "prompt_tokens": 100,
        "completion_tokens": 3,
        "prompt_cache_hit_tokens": 50,
        "prompt_tokens_details": {"cached_tokens": 50, "cache_write_tokens": 20},
    }
    assert price(MODEL, tokens) == 145_000
    assert price(FLASH, tokens) == 126_000
    with pytest.raises(ValueError, match="Invalid usage"):
        price(FLASH, dict(tokens, prompt_cache_hit_tokens=101))
