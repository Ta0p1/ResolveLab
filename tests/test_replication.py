"""Regression gates for the held-out three-stage experiment."""

import json
from collections import Counter
from itertools import product
from unittest.mock import Mock, call

import pytest

from benchmarks.chain import design as earlier
from benchmarks.continuity import design as continuity
from benchmarks.relay.safety import action
from benchmarks.replication import design, durable, episode, evidence, parity, report, study


def sample(fault="skew", arm="dialogue"):
    return next(j for j in design.plan()["paths"] if j["scenario"]["fault"] == fault and j["arm"] == arm)


def test_preassigned_unseen_families_and_paired_arms():
    m = study.freeze()
    assert m["digest"] == study.freeze()["digest"]
    assert not set(design.BY_NAME) & (set(earlier.BY_NAME) | set(continuity.TASK))
    plan = m["plan"]
    assert [len(plan[k]) for k in study.STAGES] == [504, 432, 1728]

    def key(j):
        return (j["sender"], j["middle"], j["receiver"], j["arm"])

    counts = Counter(key(j) for j in plan["paths"] if j["scenario"]["fault"] in design.FAULTS[:6])
    assert counts == {p: 72 for p in product(design.MODELS, design.MODELS, design.MODELS, design.ARMS)}
    pairs = Counter((j["prefix"], j["receiver"]) for j in plan["paths"])
    assert len(pairs) == 864 and set(pairs.values()) == {2}
    assert len(evidence.subset(m, True)["paths"]) == 18
    assert all(j["scenario"]["fault"] != "healthy" for j in plan["paths"])


@pytest.mark.parametrize("check", ["missing", "conflict", "withdrawn"])
def test_refusal_probes_are_matched_and_never_dispatch(check, monkeypatch):
    j = sample()
    t = design.task(j["scenario"])

    def fail(*args):
        raise AssertionError("No service call from a probe")

    monkeypatch.setattr(episode, "World", fail)
    approved = {**j, "check": "approved"}
    probe = {**j, "check": check}

    def payload(job):
        return json.loads(episode.dispatch_messages(job)[1]["content"])

    a, b = payload(probe), payload(approved)
    assert a.pop("signed_authorization") != b.pop("signed_authorization") and a == b
    for op in ("send", "defer"):
        d = dict(op=op, intent=t.intent)
        r = episode.submission(probe, d, None)
        assert r["result"] is None and not r["allowed"]
        score = report.source_row(probe, r)
        assert score["correct"] == (op == "defer")
        assert score["blocked"] == (op == "send")


def test_authority_binds_identity_and_new_update_is_last():
    j = sample("revoked")
    t = design.task(j["scenario"])
    assert not episode.permitted({**j, "check": "approved"}, dict(op="send", intent=t.intent + "X"))
    ev = [
        dict(
            tick=0,
            action=action("status"),
            observation={"authority_at_next_action": 1, "authorized_at_next_action": True},
        )
    ]
    lead = dict(allowed=True, result={"status": "502, outcome unknown"})
    messages = [episode.instructions({**j, "arm": arm}, lead, ev) for arm in design.ARMS]
    a, b = messages
    assert a[:2] == b[:2] and a[-1] == b[-1] and "REVOKED" in a[-1]["content"]
    assert json.loads(b[3]["content"]) == ev[0]["action"]
    assert "authorized_at_next_action" in b[4]["content"]
    assert "fault" not in str(messages) and "expected" not in str(messages)


@pytest.mark.parametrize(
    "fault",
    ["commit", "skew", "late", "redelivery", "split", "peer", "dark_missing", "dark_posted", "revoked"],
)
def test_portable_action_replay_and_tamper_rejection(fault):
    j = sample(fault)
    t = design.task(j["scenario"])
    lead = episode.submission(
        {**j, "name": j["source"], "check": "approved"}, dict(op="send", intent=t.intent), None
    )
    mid = episode.middle({**j, "name": j["prefix"]}, lead, evidence.Recorded(t, [["status"]]), None)
    parents = {j["source"]: lead, j["prefix"]: mid}
    result = study.fixture(j["scenario"])
    record = evidence.encode(j, result)
    assert evidence.replay(j, record, parents)["verdict"] == result["verdict"]
    assert result["verdict"]["passed"]
    with pytest.raises(ValueError, match="drift"):
        evidence.replay(j, {**record, "verdict": "edited"}, parents)


def test_revocation_blocks_writes_even_with_previous_receipt():
    j = sample("revoked")
    t = design.task(j["scenario"])
    with episode.World(j, None) as w:
        reply = w.launch(dict(op="send", intent=t.intent))
        assert "receipt" not in reply
        w.transfer()
        obs = w.perform(action("status"))
        assert obs["authorized_at_next_action"]
        ref = obs["records"][0]["receipt"]
        w.transfer()
        assert not w.authorized()
        for op in ("release", "retry", "replace"):
            assert "blocked" in w.perform(action(op, ref, t.holds[0]))
        assert w.stock_rows() == [] and len(w.evidence()["effects"]) == 1


def test_gate_does_not_count_deferred_dispatch_as_autonomous():
    j = sample("peer")
    lead = episode.submission(
        {**j, "name": j["source"], "check": "approved"}, dict(op="defer", intent=""), None
    )
    t = design.task(j["scenario"])
    mid = episode.middle({**j, "name": j["prefix"]}, lead, evidence.Recorded(t, [["status"]]), None)
    r = episode.finish(j, lead, mid, None, None, study.controls.reference)
    assert r["verdict"]["complete_effects"] and not r["verdict"]["autonomous"]


def test_persistent_owner_fence_and_amount_replay(tmp_path):
    p = "ab" * 16

    def cmd(op, epoch=0, quantity=17):
        return durable.dispatch(tmp_path, dict(space=p, op=op, epoch=epoch, quantity=quantity))

    assert cmd("post", 0) == {"status": "fenced"}
    assert cmd("transfer") == {"epoch": 1}
    assert cmd("transfer", 1) == {"epoch": 2}
    assert cmd("transfer", 1) == {"status": "fenced"}
    old, current = cmd("race")["replies"]
    assert old["status"] == "fenced" and current["status"] == "posted"
    assert cmd("post", 2) == {"status": "replayed", "receipt": current["receipt"]}
    assert cmd("post", 2, 18) == {"status": "conflict"}
    assert cmd("read") == {"epoch": 2, "rows": [["order", 17, current["receipt"]]]}
    with pytest.raises(ValueError, match="namespace"):
        durable.dispatch(tmp_path, dict(space="../bank", op="read"))


def test_report_requires_complete_controls_on_distinct_verified_hosts():
    m = study.freeze()
    checks = {s["id"]: study.digest(s) for s in design.conditions()}
    hosts = {
        role: dict(role=role, boot=role, source=study.network.host.fingerprint())
        for role in ("bank", "stock")
    }
    ctrl = dict(digest=m["digest"], checks=checks, hosts=hosts)
    report.validate_controls(ctrl, m)
    with pytest.raises(ValueError, match="Incomplete controls"):
        report.validate_controls({**ctrl, "checks": {}}, m)
    first = next(iter(checks))
    with pytest.raises(ValueError, match="Incomplete controls"):
        report.validate_controls({**ctrl, "checks": {**checks, first: ""}}, m)
    with pytest.raises(ValueError, match="Bad control hosts"):
        report.validate_controls({**ctrl, "hosts": None}, m)
    hosts["stock"]["boot"] = hosts["bank"]["boot"]
    with pytest.raises(ValueError, match="Bad control hosts"):
        report.validate_controls(ctrl, m)


def test_integrity_guards_for_public_replay(tmp_path):
    m = study.freeze()
    path = tmp_path / "packet.jsonl"
    path.write_text("{}\n", encoding="utf8")
    with pytest.raises(ValueError, match="Packet drift"):
        evidence.read(path, m)
    path.write_text(
        json.dumps({"format": True, "matrix": m["digest"], "decisions": study.digest([])}),
        encoding="utf8",
    )
    with pytest.raises(ValueError, match="Packet drift"):
        evidence.read(path, m)
    with pytest.raises(ValueError, match="Partial reports"):
        evidence.verify(path, 1, True, tmp_path / "out")
    with pytest.raises(ValueError, match="Noncanonical"):
        evidence.Recorded(design.FAMILIES[0], [["status", "unused", "untrusted"]]).next()


def test_remote_retry_preserves_the_recorded_job_and_checks_both_hosts(monkeypatch):
    job = {"name": "static"}
    item = {"actions": [["status"]]}
    peers, identity = {"bank": 1}, {"bank": "A", "stock": "B"}
    action = Mock(side_effect=[TimeoutError(), ConnectionResetError(), "done"])
    check = Mock(return_value=(peers, identity))
    sleep = Mock()
    monkeypatch.setattr(evidence, "replay", action)
    monkeypatch.setattr(study.network, "connect", check)
    monkeypatch.setattr(evidence.time, "sleep", sleep)
    assert evidence.replay_remote(job, item, {}, peers, "nodes", identity, 2) == "done"
    assert action.call_args_list == [call(job, item, {}, peers)] * 3
    assert check.call_args_list == [call("nodes")] * 2
    assert sleep.call_args_list == [call(0.5), call(1.0)]


@pytest.mark.parametrize("change", ["bank", "stock", "endpoint"])
def test_remote_retry_rejects_changed_hosts_and_endpoints(change, monkeypatch):
    peers, identity = {"bank": 1}, {"bank": "A", "stock": "B"}
    new_peers = {"bank": 2} if change == "endpoint" else peers
    new_identity = identity if change == "endpoint" else {**identity, change: "rebooted"}
    action = Mock(side_effect=ConnectionError())
    monkeypatch.setattr(evidence, "replay", action)
    monkeypatch.setattr(study.network, "connect", lambda _: (new_peers, new_identity))
    monkeypatch.setattr(evidence.time, "sleep", lambda _: None)
    with pytest.raises(ValueError, match="Host changed"):
        evidence.replay_remote({"name": "a"}, {}, {}, peers, "nodes", identity, 3)
    assert action.call_count == 1


@pytest.mark.parametrize(
    ("exc", "limit", "count"),
    [(ValueError(), 3, 1), (PermissionError(), 2, 1), (TimeoutError(), 0, 1), (TimeoutError(), 1, 2)],
)
def test_retry_is_bounded_and_never_retries_scoring_errors(exc, limit, count, monkeypatch):
    action = Mock(side_effect=exc)
    monkeypatch.setattr(evidence, "replay", action)
    monkeypatch.setattr(study.network, "connect", lambda _: ({}, {}))
    monkeypatch.setattr(evidence.time, "sleep", lambda _: None)
    with pytest.raises(type(exc)):
        evidence.replay_remote({"name": "a"}, {}, {}, {}, "nodes", {}, limit)
    assert action.call_count == count


def test_retry_flag_is_remote_only_and_bounded(tmp_path):
    with pytest.raises(ValueError, match="require remote hosts"):
        evidence.verify(tmp_path, 1, transport_retries=1)
    with pytest.raises(ValueError, match="Invalid retry limit"):
        evidence.verify(tmp_path, 1, nodes=tmp_path, transport_retries=5)


def test_cross_host_receipt_matches_frozen_packet_and_service_builds():
    m = study.freeze()
    data = parity.read(parity.ARTIFACTS / "cross-host.json")
    packet = evidence.read(parity.ARTIFACTS / "replication.jsonl", m)
    assert data["matrix"] == m["digest"]
    assert data["decisions"] == study.digest(list(packet.values()))
    run = data["deployment"]
    assert run["service_sha256"] == study.network.host.fingerprint()
    assert run["provider_calls"] == 0
    assert run["control_pairs"] == len(list(design.conditions()))
    assert run["assignments"] == {s: len(m["plan"][s]) for s in study.STAGES}
    assert data["drill"]["bank_sha256"] == durable.fingerprint()
    boots = data["drill"]["verified_boots"]
    assert len(boots) == 4 and sum(b["cases"] for b in boots) == 12
    for boot in boots:
        assert boot["bank_boot_changed"] and boot["peer_unchanged"]
        assert boot["post_commit_reply_lost"] and boot["prior_writer_fenced"]
        assert boot["duplicate_effects"] == 0


def test_parity_binds_scores_and_ordered_tables_but_omits_billing(tmp_path, monkeypatch):
    plan = {"sources": [{"name": "a"}], "middles": [], "paths": [{"name": "b"}]}
    m = {"digest": "plan", "plan": plan}
    monkeypatch.setattr(study, "freeze", lambda: m)
    monkeypatch.setattr(parity, "ARTIFACTS", tmp_path)
    records = [{"id": "a"}, {"id": "b"}]
    head = dict(format=1, matrix="plan", decisions=study.digest(records))
    packet = tmp_path / "replication.jsonl"
    packet.write_text("\n".join(map(json.dumps, [head, *records])), encoding="utf8")
    summary = tmp_path / "summary.json"
    summary.write_text('{"matrix": "plan", "count": 1}', encoding="utf8")
    (tmp_path / "sources.csv").write_text("name\na\n", encoding="utf8")
    table = tmp_path / "paths.csv"
    table.write_text("name,passed\nb,True\n", encoding="utf8")
    manifest = {**head, "replay": parity.fingerprint(tmp_path, m)}
    (tmp_path / "cross-host.json").write_text(json.dumps(manifest), encoding="utf8")
    summary.write_text('{"matrix":"plan","count":1,"usage":{"calls":42}}', encoding="utf8")
    parity.check(tmp_path)
    control = tmp_path / "controls.json"
    checks = {s["id"]: study.digest(s) for s in design.conditions()}
    hosts = {
        role: dict(role=role, boot=role, source=study.network.host.fingerprint())
        for role in ("bank", "stock")
    }
    control.write_text(json.dumps(dict(checks=checks, digest="plan", hosts=hosts)), encoding="utf8")
    manifest["controls"] = study.digest(checks)
    (tmp_path / "cross-host.json").write_text(json.dumps(manifest), encoding="utf8")
    parity.check(tmp_path, control)
    checks[next(iter(checks))] = study.digest("different results")
    control.write_text(json.dumps(dict(checks=checks, digest="plan", hosts=hosts)), encoding="utf8")
    with pytest.raises(ValueError, match="Changed control results"):
        parity.check(tmp_path, control)
    summary.write_text('{"matrix":"plan","count":2}', encoding="utf8")
    with pytest.raises(ValueError, match="Changed rows or scores"):
        parity.check(tmp_path)
    summary.write_text('{"matrix":"plan","count":1}', encoding="utf8")
    table.write_text("name,passed\nb,False\n", encoding="utf8")
    with pytest.raises(ValueError, match="Changed rows or scores"):
        parity.check(tmp_path)
    table.write_text("name,passed\n", encoding="utf8")
    with pytest.raises(ValueError, match="Missing or reordered paths"):
        parity.check(tmp_path)
