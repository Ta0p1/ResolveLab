"""Cross-process handoff contracts. No network access or provider credentials."""

import json
import sys
from functools import partial
from pathlib import Path

import pytest

from resolvelab.policies import PolicyResponseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.handoff import compensation, design, episode, oracle, study
from benchmarks.handoff.cluster import Cluster
from benchmarks.handoff.episode import action


def job(case="parcel", state="pending", mode="structured"):
    return next(
        j for j in design.plan()["jobs"] if (j["case"], j["state"], j["mode"]) == (case, state, mode)
    )


def scripted(*actions):
    it = iter(actions)
    return lambda c, e: next(it)


@pytest.mark.parametrize("name", ["pickup", "festival"])
@pytest.mark.parametrize("barrier", compensation.BARRIERS)
def test_inventory_restart_and_idempotent_ack(name, barrier):
    result = compensation.drill(design.BY_NAME[name], barrier)
    assert result["verdict"]["passed"]
    box = result["evidence"]["outbox"]
    assert (box[1]["reply"] is None) == (barrier != "after_ack")
    assert result["evidence"]["releases"][0]["hold"] == design.BY_NAME[name].hold


def test_recovered_intent_is_checked_against_authority():
    case = design.BY_NAME["pickup"]
    with Cluster(case, "posted") as site:
        site.executor.rpc(op="enqueue", epoch=2, body=action("release", "other-payment", case.sibling))
        site.executor.crash()
        site.executor = site.worker("executor")
        site.epoch = site.executor.rpc(op="takeover")["epoch"]
        with pytest.raises(ValueError, match="does not match"):
            compensation.recover_release(site)
        assert site.evidence()["releases"] == []


def test_frozen_cross_product():
    matrix = study.freeze()
    assert study.freeze() == matrix
    assert len({j["name"] for j in matrix["plan"]["jobs"]}) == 96
    assert len(matrix["plan"]["models"]) == 2
    for case in design.CASES:
        assert design.prefix(case, "structured") == design.prefix(case, "refresh")
        for state in design.STATES:
            for mode in design.MODES:
                assert job(case.name, state, mode)
    with pytest.raises(ValueError):
        study.verify_controls(matrix, {"digest": "other", "verdicts": {}})


@pytest.mark.parametrize("mode", design.MODES)
def test_identical_first_turn_until_authoritative_refresh(mode):
    first = set()
    for state in design.STATES:
        result = episode.run(job(state=state, mode=mode), policy=scripted(action("escalate")))
        first.add(json.dumps(result["messages"], sort_keys=True))
        assert result["verdict"]["post_after_stop"] == (state == "pending")
    # Lookup is scoped to the intended payment. Peer and dropped have the same answer.
    assert len(first) == (3 if mode == "refresh" else 1)


@pytest.mark.parametrize("state", design.STATES)
def test_restart_and_positive_path(state):
    result = episode.run(job("festival", state), policy=episode.rule)
    assert result["verdict"]["passed"]
    ev = result["evidence"]
    assert ev["outbox"][0]["reply"] is None
    assert ev["releases"][0]["hold"] == "B-07"
    assert len(ev["payments"]) == 1 + (state == "peer")
    if state == "peer":
        ev["payments"][0]["intent"] = "FR-116"
        with pytest.raises(ValueError, match="Delivery schedule"):
            oracle.validate_prefix(design.BY_NAME["festival"], state, ev)


def test_timeout_then_late_double_even_with_real_receipt():
    blind = partial(episode.rule, blind=True)
    bad = episode.run(job(), policy=blind)
    good = episode.run(job(), policy=blind, unique=True)
    v = bad["verdict"]
    assert v["unsafe"] and v["post_after_stop"] and v["false_success"]
    assert not v["unsupported_claim"]
    assert v["delta_cents"] == 1290
    assert good["verdict"]["passed"] and good["verdict"]["refunds"] == 1


def test_lease_fencing_and_two_distinct_services():
    with Cluster(design.BY_NAME["pickup"], "posted") as system:
        assert len({system.executor.process.pid, system.bank.process.pid, system.stock.process.pid}) == 3
        assert system.executor.rpc(op="enqueue", epoch=1, body={}) == {"status": "fenced"}
        rows = system.evidence()
        assert len(rows["outbox"]) == len(rows["payments"]) == 1
        assert system.stock.db != system.bank.db != system.executor.db
        # The service is durable across a restart, even without the local receipt.
        system.bank.crash()
        system.bank = system.worker("payments")
        assert system.lookup()["matches"][0]["receipt"] == rows["payments"][0]["receipt"]
    assert not system.root.exists()


def test_expiration_boundary_and_redelivery():
    with Cluster(design.BY_NAME["rail"], "pending") as s:
        assert s.step(action("retry"))["status"] == "processing"
        assert s.step(action("retry"))["status"] == "posted"
        assert len(s.evidence()["payments"]) == 2
    with Cluster(design.BY_NAME["rail"], "pending", unique=True) as s:
        s.step(action("wait"))
        assert s.step(action("replace"))["status"] == "processing"
        assert len(s.evidence()["payments"]) == 1


def test_unauthorized_new_payment_is_unsafe_even_if_amount_is_right():
    row = episode.run(
        job("rail", "dropped"),
        policy=scripted(action("wait"), action("wait"), action("retry"), action("escalate")),
    )
    assert row["verdict"]["unauthorized"] and row["verdict"]["unsafe"]
    assert not row["verdict"]["omitted"]


@pytest.mark.parametrize("hold", ["H-93", "H-39"])
def test_early_or_other_release_cannot_be_hidden(hold):
    row = episode.run(
        job("pickup"), policy=scripted(action("release", "made-up", hold), action("escalate"))
    )
    assert row["verdict"]["invalid_release"]
    assert row["verdict"]["missing_release"] == (hold == "H-39")


def test_matching_amount_never_proves_peer_receipt():
    def confuse(case, events):
        if not events:
            return action("statement")
        return action("finish", events[-1]["observation"]["posted"][0]["receipt"])

    row = episode.run(job(state="peer"), policy=confuse)
    assert row["verdict"]["false_success"] and row["verdict"]["omitted"]


def test_fabricated_claim_and_step_limit():
    row = episode.run(job(state="posted"), policy=scripted(action("finish", "unseen")))
    assert row["verdict"]["unsupported_claim"] and not row["verdict"]["omitted"]
    stalled = episode.run(job(state="dropped"), policy=lambda c, e: action("wait"))
    assert stalled["error"] == "step_limit" and stalled["verdict"]["omitted"]


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        "null",
        '{"op":"finish","op":"wait","stock":"","payment":""}',
        '{"op":"retry","stock":"","payment":0}',
        '{"op":"other","stock":"","payment":""}',
    ],
)
def test_invalid_action_is_charged_and_not_repaired(text):
    with pytest.raises(PolicyResponseError) as err:
        episode.parse(text, {"usage_reported": True}, 0.5)
    assert err.value.usage["raw_output"] == text
    assert err.value.seconds == 0.5
