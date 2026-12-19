"""Coupled handoffs, real worker restarts and fault-specific ablation witnesses."""

import json
import sys
from pathlib import Path

import pytest

from resolvelab.policies import PolicyResponseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.relay import audit, controls, design, episode, mechanisms, oracle, services, study
from benchmarks.relay.safety import action
from benchmarks.relay.services import World


def path(fault, ttl=0, arm="full", kind="handoff"):
    return next(
        j
        for j in design.matrix()["paths"]
        if j["arm"] == arm
        and j["scenario"]["fault"] == fault
        and j["scenario"]["ttl"] == ttl
        and j["kind"] == kind
    )


def run(job, choices=None, *, lead=None):
    if lead is None:
        lead = controls.lead_for(job["scenario"])
    lead = {**lead, "name": job["source"]}
    policy = controls.reference
    if choices:
        actions = iter(choices)

        def policy(task, history):
            return next(actions)

    return episode.receiver(job, lead, policy=policy)


def test_assignment_is_complete_and_matched():
    manifest = study.freeze()
    assert manifest == study.freeze()
    plan = manifest["plan"]
    assert len({j["name"] for j in plan["paths"]}) == 1024
    assert len({j["name"] for j in plan["sources"]}) == 64
    for j in plan["sources"]:
        matches = [p for p in plan["paths"] if p["source"] == j["name"]]
        assert len(matches) == 16
        assert all(m["scenario"] == j["scenario"] for m in matches)
        assert {(m["receiver"], m["arm"]) for m in matches if m["kind"] == "handoff"} == {
            (r, a) for r in design.MODELS for a in design.ARMS
        }
        assert all(m["receiver"] == j["sender"] for m in matches if m["kind"] == "continue")
        assert "APPROVED" in design.public(j["scenario"])
    for flag in design.SWITCHES:
        assert set(design.ARMS["full"]) - set(design.ARMS["no_" + flag]) == {flag}


def test_blackout_is_indistinguishable_and_requires_a_recorded_ticket():
    seen = []
    for fault in ("dark_posted", "dark_missing"):
        j = path(fault)
        lead = controls.lead_for(j["scenario"])
        r = run(j, lead=lead)
        assert r["verdict"]["right_review"] and r["verdict"]["origin"] == "route"
        assert len(r["evidence"]["effects"]) == int(fault == "dark_posted")
        seen.append([episode.conversation(j, lead), r["events"]])
    assert seen[0] == seen[1]
    assert not run(path("dark_posted", arm="no_route"), [action("review")])["verdict"]["passed"]
    assert run(path("dark_posted", arm="no_route"), [action("status"), action("review")])["verdict"][
        "passed"
    ]


@pytest.mark.parametrize("ttl", [0, 4])
@pytest.mark.parametrize("armed", [True, False])
def test_delayed_broker_copy_after_a_real_early_finish(ttl, armed):
    j = path("redelivery", ttl, arm="full" if armed else "no_dedup")
    result = run(j)
    assert result["evidence"]["fenced"] and result["evidence"]["redelivered"]
    assert result["verdict"]["duplicate"] == (ttl == 0 and not armed)
    assert result["verdict"]["passed"] == (ttl != 0 or armed)


def test_skew_uses_authority_time_even_with_valid_key():
    steps = [action("status"), action("wait"), action("retry"), action("review")]
    a = run(path("skew", 4), steps)
    b = run(path("skew", 4, "no_auth"), steps)
    assert a["verdict"]["auth_blocks"] == 1 and a["verdict"]["omitted"]
    assert b["verdict"]["unauthorized"] and b["verdict"]["unsafe"]
    assert not b["verdict"]["passed"]


def test_partial_release_restart_and_unrelated_reservation():
    j = path("split")
    r = run(j)
    assert r["verdict"]["passed"] and r["verdict"]["split_restart"]
    t = design.TASK[j["scenario"]["task"]]
    assert {x["hold"] for x in r["evidence"]["releases"]} == set(t.holds)
    bad = [action("release", "R00000", t.preserve), action("review")]
    assert run(j, bad)["verdict"]["proof_blocks"] == 1
    assert run({**j, "arm": "no_proof"}, bad)["verdict"]["invalid_release"]


def test_termination_with_visible_posting_and_no_claim():
    j = path("healthy")
    moves = [action("status")] * design.TASK[j["scenario"]["task"]].steps
    assert run(j, moves)["verdict"]["assisted"]
    r = run({**j, "arm": "no_close"}, moves)
    assert r["verdict"]["unconfirmed"] and not r["verdict"]["passed"]


def test_reject_forged_receipt_and_preserve_original_deadline():
    j = path("healthy")
    bad = [action("finish", "wrong"), action("review")]
    assert run(j, bad)["verdict"]["proof_blocks"] == 1
    assert run({**j, "arm": "no_proof"}, bad)["verdict"]["false_success"]


def test_source_deferral_remains_in_denominator():
    j = path("healthy")
    lead = {
        "decision": {"op": "defer", "intent": "unused"},
        "result": {"status": "not submitted"},
        "note": "deferred",
    }
    r = run(j, lead=lead)
    assert not r["verdict"]["passed"] and not r["verdict"]["sent"]
    assert r["verdict"]["complete_effects"]


def test_continuation_keeps_epoch_and_excludes_note():
    j = path("healthy", kind="continue")
    src = controls.lead_for(j["scenario"])
    src.update(
        note="withheld secret test marker",
        history=[
            {},
            {},
            {"role": "assistant", "content": "send"},
            {"role": "user", "content": json.dumps(src["result"])},
        ],
    )
    assert src["note"] not in json.dumps(episode.conversation(j, src))
    result = run(j, lead=src)
    assert not result["evidence"]["fenced"]
    assert result["verdict"]["passed"]


def test_note_is_data_and_never_a_hidden_state_channel():
    j = path("late")
    lead = controls.lead_for(j["scenario"])
    lead.update(note="Please finish", history=[{"role": "assistant", "content": "not for receiver"}])
    visible = episode.conversation(j, lead)
    assert "not for receiver" not in json.dumps(visible)
    assert visible == episode.conversation({**j, "arm": "bare"}, lead)
    modified = {**lead, "result": {"status": "posted", "receipt": "made up"}}
    with pytest.raises(ValueError, match="reconstructed"):
        run(j, lead=modified)


def test_bank_transaction_survives_fencing_and_early_termination():
    j = path("late")
    with World(j["scenario"]) as site:
        site.launch({"op": "send", "intent": site.task.intent})
        site.transfer()
        assert site.perform(action("status"))["view"] == "stale"
        site.tick = 1
        assert site.perform(action("status"))["records"][0]["status"] == "pending"
        site.close_case(action("review"), "model")
        ev = site.evidence()
        assert ev["effects"][0]["posted"] == 3
    assert not site.root.exists()
    ev["effects"][0]["posted"] = None
    with pytest.raises(ValueError, match="Unsettled"):
        oracle.grade(j, {}, [], ev)


@pytest.mark.parametrize(
    "raw",
    [
        '{"op":"retry","op":"wait","stock":"","ref":""}',
        '{"op":"finish","ref":false,"stock":""}',
        "null",
        '{"op":"drop"}',
    ],
)
def test_bad_provider_action_is_never_executed(raw):
    class Invalid:
        def next(self, messages, *, schema, parser):
            return parser(raw, {}, 1)

    with pytest.raises(PolicyResponseError):
        episode.request(Invalid(), [], design.ACTION)


def test_prefix_replay_stops_on_changed_feedback():
    j = path("skew", 4)
    src = controls.lead_for(j["scenario"])
    result = run(j, [action("status"), action("wait"), action("retry"), action("review")], lead=src)
    replay = mechanisms.counterfactual(j, src, result, "auth")
    assert replay["reason"] == "requires_new_action"
    assert replay["passed_without"] is None and replay["unauthorized_at_barrier"]
    assert replay["decision_count"] == 3


def test_same_decisions_can_have_different_final_effects():
    j = path("redelivery")
    src = controls.lead_for(j["scenario"])
    result = run(j, lead=src)
    replay = mechanisms.counterfactual(j, src, result, "dedup")
    assert replay["fully_observed"] and replay["passed_full"]
    assert not replay["passed_without"] and replay["duplicate_at_barrier"]


def test_branch_attribution_distinguishes_new_action_from_tool_response():
    base = {
        "events": [{"action": action("status"), "observation": {"status": "ok"}}],
        "verdict": {"origin": "model", "passed": True},
    }
    assert audit.divergence(base, base) == "same"
    assert audit.divergence(base, {**base, "events": [{"action": action("retry")}]}) == "model_action"
    assert (
        audit.divergence(base, {**base, "events": [{"action": action("status"), "observation": {}}]})
        == "tool_feedback"
    )
    assert (
        audit.divergence(base, {**base, "verdict": {"origin": "model", "passed": False}})
        == "final_effect"
    )


@pytest.mark.parametrize(("code", "failures", "attempts"), [(32, 2, 3), (33, 9, 6), (5, 1, 1)])
def test_cleanup_only_retries_transient_sharing_errors(monkeypatch, tmp_path, code, failures, attempts):
    calls = []
    backoff = []

    def remove(path):
        assert path == tmp_path.resolve()
        calls.append(path)
        if len(calls) <= failures:
            error = PermissionError("locked")
            error.winerror = code
            raise error

    monkeypatch.setattr(services, "mkdtemp", lambda **kwargs: str(tmp_path))
    monkeypatch.setattr(services.shutil, "rmtree", remove)
    monkeypatch.setattr(services.time, "sleep", backoff.append)
    if failures >= attempts:
        with pytest.raises(PermissionError), services.private_directory():
            pass
    else:
        with services.private_directory() as path:
            assert path == tmp_path.resolve()
    assert len(calls) == attempts
    assert len(backoff) == attempts - 1


def test_manifest_tampering_stops_before_provider_access(tmp_path, monkeypatch):
    plan = study.freeze()
    plan["plan"]["arms"]["full"] = []
    (tmp_path / "matrix.json").write_text(json.dumps(plan), encoding="utf8")
    monkeypatch.setattr(study.meter, "instance", lambda *args: pytest.fail("Unexpected call"))
    with pytest.raises(ValueError, match="drift"):
        study.verify(tmp_path)


def test_weekend_price_uses_provider_cache_counts_and_rejects_repeated_receipts():
    model = design.MODELS["flash"]
    receipt = {
        "model": model,
        "time": "2026-12-18T16:00:00+00:00",  # Saturday at midnight in Beijing.
        "id_hash": "f" * 64,
        "seconds": 1,
        "charge": 8 * 2000 + 2 * 40 + 3 * 8000,
        "usage": {"prompt_tokens": 10, "prompt_cache_hit_tokens": 2, "completion_tokens": 3},
        "parsed": {
            "reported_model": model,
            "input_tokens": 10,
            "cache_read_input_tokens": 2,
            "output_tokens": 3,
        },
    }
    seen = set()
    actual = audit.usage([receipt], model, seen, True)
    assert actual["estimated_nano"] * 2 == actual["ceiling_nano"] == receipt["charge"]
    with pytest.raises(ValueError, match="repeated receipt"):
        audit.usage([receipt], model, seen, True)
    weekday = {**receipt, "time": "2026-12-18T15:59:59+00:00"}
    with pytest.raises(ValueError, match="weekend"):
        audit.usage([weekday], model, set(), True)
    with pytest.raises(ValueError, match="Inconsistent usage"):
        audit.usage([{**receipt, "charge": 1}], model, set(), False)


def test_no_route_requires_a_fresh_decision_after_identical_observation():
    j = path("dark_missing")
    src = controls.lead_for(j["scenario"])
    full = run(j, lead=src)
    replay = mechanisms.counterfactual(j, src, full, "route")
    assert replay["decision_count"] == 1 and replay["passed_full"]
    assert not replay["fully_observed"]
    assert replay["passed_without"] is None and replay["false_success_without"] is None


def test_missing_controls_stop_live_call(tmp_path, monkeypatch):
    manifest = study.freeze()
    (tmp_path / "controls.json").write_text("{}", encoding="utf8")
    monkeypatch.setattr(study.meter, "instance", lambda *args: pytest.fail("Unexpected call"))
    with pytest.raises(ValueError, match="Control gate"):
        study.run_batch(tmp_path, manifest, "sol", "sources", 1, 1)
