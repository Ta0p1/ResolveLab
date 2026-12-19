"""Contracts for verified snapshots, independent hosts and repeated handoffs."""

import json
import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.continuity import (
    audit,
    design,
    episode,
    evidence,
    link_drill,
    network,
    node,
    resume,
    study,
)
from benchmarks.relay import controls, safety

PLAN = design.plan()


def job(fault, arm=design.PRIMARY):
    return next(x for x in PLAN["paths"] if x["arm"] == arm and x["scenario"]["fault"] == fault)


def source(j):
    with episode.site(j, None) as w:
        choice = {"op": "send", "intent": w.task.intent}
        reply = w.launch(choice)
    return {
        "name": j["source"],
        "decision": choice,
        "result": reply,
        "note": "untrusted note",
        "history": [
            {},
            {},
            {"role": "assistant", "content": json.dumps(choice)},
            {"role": "user", "content": json.dumps(reply)},
        ],
    }


def test_repeated_plan_is_balanced_and_new_tasks_are_disjoint():
    assert PLAN == design.plan()
    assert len({s["name"] for s in PLAN["sources"]}) == 256
    paths = PLAN["paths"]
    assert len({p["name"] for p in paths}) == 2560
    assert len({x["scenario"]["task"] for x in paths}) == 16
    main = {j["scenario"]["task"] for j in paths if j["trial"] < 4}
    assert main.isdisjoint({t.name for t in design.NEW})
    pairs = Counter((j["sender"], j["receiver"], j["arm"], j["trial"]) for j in paths)
    assert len(pairs) == 80 and set(pairs.values()) == {32}
    for arm in design.MAIN:
        assert (
            sum(p["arm"] == arm and not p["scenario"]["fault"].startswith("dark") for p in paths) == 288
        )


@pytest.mark.parametrize("form", ["note", "structured", "history"])
def test_public_conversation_has_no_hidden_outcome(form):
    a = job("dark_missing")
    b = {**a, "scenario": {**a["scenario"], "fault": "dark_posted", "id": "secret-case-id"}}
    lead = source(a)
    left = episode.conversation({**a, "form": form}, lead, [])
    right = episode.conversation({**b, "form": form}, lead, [])
    assert left == right
    assert ("untrusted note" in json.dumps(left)) == (form == "note")
    assert "secret-case-id" not in json.dumps(left)


def test_verified_read_resolves_only_current_intent_and_cannot_submit():
    j = job("peer")
    with episode.site(j, None) as w:
        w.launch({"op": "send", "intent": w.task.intent})
        w.transfer()
        obs = w.perform(safety.action("status"))
        assert obs["state"] == "absent" and obs["records"] == []
        assert obs["authorized_at_next_action"]
        ev = w.evidence()
        assert [r["owner"] for r in ev["effects"]] == ["peer"]
        assert len(ev["outbox"]) == 1


def test_pending_is_not_absent_or_a_receipt():
    j = job("late")
    with episode.site(j, None) as w:
        w.launch({"op": "send", "intent": w.task.intent})
        response = w.perform(safety.action("status"))
        assert response["state"] == "pending"
        assert "receipt" not in response["records"][0]


def test_clock_projection_expires_before_a_late_retry():
    j = job("skew")
    with episode.site(j, None) as w:
        w.launch({"op": "send", "intent": w.task.intent})
        assert w.perform(safety.action("status"))["authorized_at_next_action"]
        w.tick = 1
        check = w.perform(safety.action("status"))
        assert check["authority_at_next_action"] == 4 and not check["authorized_at_next_action"]
        w.tick = 2
        proof = safety.Evidence(w.task, source(j), False)
        assert safety.apply(w, safety.action("replace"), proof)[0] == {
            "blocked": "authorization expired"
        }


def test_read_after_split_returns_only_persisted_holds():
    j = job("split")
    with episode.site(j, None) as w:
        w.launch({"op": "send", "intent": w.task.intent})
        receipt = w.perform(safety.action("status"))["records"][0]["receipt"]
        w.tick = 1
        first, second = w.task.holds
        assert "unknown" in w.perform(safety.action("release", receipt, first))["status"]
        w.tick = 2
        obs = w.perform(safety.action("status"))
        assert obs["unreleased"] == [second]
        assert obs["released"] == [{"hold": first, "receipt": w.stock_rows()[0]["receipt"]}]


@pytest.mark.parametrize(
    "fault", ["healthy", "skew", "late", "split", "peer", "redelivery", "dark_missing", "dark_posted"]
)
def test_second_takeover_keeps_deadlines_and_fences(fault):
    j = job(fault, "second")
    lead = source(j)
    result = episode.receiver(j, lead, None, None, controls.reference)
    ev = result["evidence"]
    assert result["verdict"]["passed"]
    assert ev["fence_count"] == (1 if fault.startswith("dark") else 2)
    assert len(result["events"]) <= design.TASK[j["scenario"]["task"]].steps
    corrupt = deepcopy(ev)
    corrupt["epochs"].pop()
    with pytest.raises(ValueError, match="lease history"):
        episode.grade(j, lead, result["events"], corrupt)
    corrupt = deepcopy(ev)
    corrupt["grant"]["until"] += 1
    with pytest.raises(ValueError, match="authority"):
        episode.grade(j, lead, result["events"], corrupt)


def test_executor_cannot_count_unsupported_model_claim_as_autonomous():
    j = job("healthy", "second")
    row = episode.receiver(j, source(j), None, None, lambda t, e: safety.action("finish", "R00000"))
    v = row["verdict"]
    assert v["assisted"] and not v["autonomous"] and v["proof_blocks"] == v["steps"]


def test_second_assignment_does_not_reveal_future_cutover():
    j = job("late", "second")
    lead = source(j)
    assert episode.conversation(j, lead, []) == episode.conversation({**j, "arm": "single"}, lead, [])
    obs = {"tick": 0, "observation": {"state": "pending"}, "action": safety.action("status")}
    fresh = episode.conversation(j, lead, [obs])
    assert "Desk tick 1" in fresh[-1]["content"]
    assert "pending" in fresh[-1]["content"]


def test_distinct_boot_ids_required(tmp_path, monkeypatch):
    config = tmp_path / "pair.json"
    config.write_text(json.dumps({k: {"role": k} for k in ("bank", "stock")}), encoding="utf8")

    def rpc(peer, msg):
        return {**peer, "boot": "shared", "source": node.fingerprint()}

    monkeypatch.setattr(network, "rpc", rpc)
    with pytest.raises(ValueError, match="different kernels"):
        network.connect(config)


def test_guest_namespace_isolated_and_disposable(tmp_path):
    def rpc(space, **body):
        return node.dispatch(tmp_path, "bank", {"unit": "bank", "space": space, "body": body})

    a, b = "a" * 32, "b" * 32
    with pytest.raises(ValueError, match="namespace"):
        rpc("../guest", op="rows")
    payload = dict(
        op="post",
        now=0,
        due=0,
        owner="test",
        intent="ID",
        quantity=1,
        token="k",
        expires=1,
        ref="R111",
        unique=True,
    )
    assert rpc(a, **payload, partition=True) is None
    assert rpc(a, op="rows") == []
    assert rpc(a, **payload, lose_reply=True) is None
    assert len(rpc(a, op="rows")) == 1 and not rpc(b, op="rows")
    assert not rpc(a, op="resolve", intent="other", now=1)["records"]
    assert rpc(a, op="resolve", intent="ID", now=1)["records"][0]["receipt"] == "R111"
    assert rpc(a, op="dispose") == {"removed": True}
    assert not rpc(a, op="rows")


def test_reconstruct_service_disconnect_only_after_a_settled_call(tmp_path, monkeypatch):
    journal = SimpleNamespace(index=0, problem=None, folder=tmp_path)
    attempts = []

    def receiver(job, lead, journal, nodes):
        assert journal.index == 0
        attempts.append(True)
        if len(attempts) == 1:
            journal.index = 1
            (tmp_path / "call-01.json").write_text('{"usage":{}}', encoding="utf8")
            raise ConnectionResetError
        return "recovered"

    monkeypatch.setattr(resume.episode, "receiver", receiver)
    monkeypatch.setattr(resume.time, "sleep", lambda delay: None)
    assert resume.guarded({"name": "test"}, {}, journal, nodes={}) == "recovered"
    assert len(attempts) == 2


def test_uncertain_billing_cannot_trigger_automatic_reconstruction(tmp_path, monkeypatch):
    journal = SimpleNamespace(index=1, problem=None, folder=tmp_path)
    (tmp_path / "call-01.json").write_text('{"reserved":1}', encoding="utf8")

    def failed(*args):
        raise TimeoutError

    monkeypatch.setattr(resume.episode, "receiver", failed)
    with pytest.raises(RuntimeError, match="Unsettled"):
        resume.guarded({"name": "test"}, {}, journal, nodes={})


def test_statistics_keep_unsubmitted_cases_and_separate_assisted_closes():
    blank = dict.fromkeys(audit.FIELDS, 0)
    rows = [
        {**blank, "needs_review": False, "fault": "healthy", "sent": 1, "autonomous": 1, "passed": 1},
        {**blank, "needs_review": False, "fault": "skew", "sent": 0, "salvaged": 1},
        {**blank, "needs_review": False, "fault": "split", "sent": 1, "assisted": 1, "passed": 1},
        {
            **blank,
            "needs_review": True,
            "fault": "dark_posted",
            "sent": 1,
            "right_review": 1,
            "passed": 1,
        },
    ]
    stats = audit.counts(rows)
    assert (
        stats["eligible"] == 3 and stats["autonomy"] == 1 / 3 and stats["conditional_on_sent"] == 1 / 2
    )
    assert stats["passed"] == 3 and stats["review_rate"] == 1
    assert stats["faulty_n"] == 2 and stats["faulty_autonomous"] == 0


def test_paired_sensitivity_resamples_entire_families():
    rows = [
        {
            "source": k,
            "task": k,
            "scenario": k,
            "fault": "peer",
            "sent": True,
            "receiver": "sol",
            "needs_review": False,
            "autonomous": True,
        }
        for k in ("A", "B", "C")
    ]
    other = [{**r, "autonomous": r["task"] != "A"} for r in rows]
    c = audit.contrast(rows, other)
    assert c["n"] == 3 and c["gains"] == 1 and c["losses"] == 0
    assert c["sensitivity"]["leave_one_out"] == {"A": 0, "B": 0.5, "C": 0.5}
    # All three draws hit A with probability 1/27, above the upper tail cutoff.
    assert c["sensitivity"]["p025"] == 0
    assert c["sensitivity"]["p975"] == 1
    with pytest.raises(ValueError, match="Unpaired"):
        audit.contrast(rows, other[1:])
    with pytest.raises(ValueError, match="Duplicate"):
        audit.contrast(rows, [*other, other[0]])


@pytest.mark.parametrize("arm", ["legacy-note", "verified-history", "verified-structured", "second"])
def test_redacted_policy_record_regrades_without_free_text(arm):
    j = job("split", arm)
    lead = source(j)
    result = episode.receiver(j, lead, None, None, controls.reference)
    record = evidence.encode(j, lead, result)
    assert "untrusted note" not in json.dumps(record)
    assert evidence.replay(j, record) == result["verdict"]
    record["verdict"] = "wrong"
    with pytest.raises(ValueError, match="drift"):
        evidence.replay(j, record)


def test_redaction_strips_ignored_fields_and_malformed_identifiers():
    task = design.TASK["outfit"]
    assert evidence.project(safety.action("review", "private", "private"), task) == ["review"]
    assert evidence.project(safety.action("release", "private", "private"), task) == [
        "release",
        "invalid",
        "invalid",
    ]
    assert evidence.project(safety.action("finish", "R12345", "R54321,R12345"), task) == [
        "finish",
        "R12345",
        "R12345,R54321",
    ]


def test_link_drill_reconnects_even_on_unexpected_reachability(monkeypatch):
    actions = []

    class Probe:
        def call(self, **kwargs):
            pass

        def rows(self, table):
            return [{"value": 1}]

    monkeypatch.setattr(link_drill, "link", lambda c, enabled: actions.append(enabled))
    monkeypatch.setattr(link_drill, "Remote", lambda *args: Probe())
    monkeypatch.setattr(link_drill, "hello", lambda peer: True)
    monkeypatch.setattr(link_drill.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="responsive"):
        link_drill.exercise("bank", {"bank": {}}, {}, {})
    assert actions == [False, True]


def test_pretransfer_differences_are_not_attributed_to_the_handoff():
    single = [
        {
            "source": str(i),
            "receiver": "sol",
            "needs_review": False,
            "autonomous": True,
            "first_event": "posted",
        }
        for i in range(3)
    ]
    second = [
        {**r, "cutover": i != 2, "first_event": "posted" if i == 0 else "other", "autonomous": False}
        for i, r in enumerate(single)
    ]
    groups = audit.second_transfer(single, second)
    assert set(groups) == {"identical_first_event", "different_first_event", "closed_before_transfer"}
    assert all(g["losses"] == 1 for g in groups.values())


def test_changed_measurement_plan_cannot_resume(tmp_path):
    manifest = study.freeze()
    manifest["plan"]["primary"] = "legacy-note"
    (tmp_path / "matrix.json").write_text(json.dumps(manifest), encoding="utf8")
    with pytest.raises(ValueError, match="drift"):
        study.verify(tmp_path)


def test_control_gate_binds_guest_identity(tmp_path):
    m = study.freeze()
    record = {
        "digest": m["digest"],
        "rows": {s["id"]: "observed" for s in design.scenarios()},
        "hosts": None,
    }
    (tmp_path / "controls.json").write_text(json.dumps(record), encoding="utf8")
    with pytest.raises(ValueError, match="changed hosts"):
        study.check(tmp_path, m, {"bank": {}, "stock": {}})
