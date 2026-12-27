"""Regression tests use only synthetic decisions and isolated SQLite databases."""

import json
from collections import Counter
from itertools import product

import pytest

from benchmarks.chain import design, episode, host, network, study
from benchmarks.relay import controls, safety


def sample(fault="skew"):
    return next(
        j
        for j in design.plan()["paths"]
        if j["scenario"]["fault"] == fault and j["arm"] == "record" and not j["cut"]
    )


def prepared(j):
    with network.World(j) as w:
        decision = {"op": "send", "intent": w.task.intent}
        lead = {"name": j["source"], "decision": decision, "result": w.launch(decision)}
    with network.World(j) as w:
        choice = safety.action("status")
        _, events, closed = episode.prefix(w, lead, choice)
    return lead, dict(name=j["prefix"], events=events, closed=closed, choice=choice)


def test_design_is_balanced_and_complete():
    m = design.plan()
    assert m == design.plan()
    assert [len(m[k]) for k in ("sources", "middles", "paths")] == [192, 384, 2304]
    paths = m["paths"]
    assert len({j["name"] for j in paths}) == 2304
    assert len({j["prefix"] for j in paths}) == 384
    counts = Counter((j["arm"], j["sender"], j["middle"], j["receiver"]) for j in paths)
    expected = list(product(design.ARMS, *[design.MODELS] * 3))
    assert counts == {k: 96 for k in expected}
    assert sum(j["cut"] for j in paths) == 24
    assert all(len(design.task(j["scenario"]).holds) >= 1 for j in paths)


def test_clock_binding_preserves_source_evidence_and_has_no_oracle():
    j = sample()
    lead, mid = prepared(j)
    before = json.dumps(mid)
    outputs = {
        a: episode.instructions({**j, "arm": a}, lead, mid["events"])[-1]["content"] for a in design.ARMS
    }
    assert "authorization_window" not in outputs["relative"]
    for a in ("clock", "record"):
        assert '"authority_at_this_action":3' in outputs[a]
        assert '"valid_for_desk_tick":1' in outputs[a]
        assert '"last_permitted_desk_tick":1' in outputs[a]
        assert '"can_submit_now":true' in outputs[a]
        assert "skew" not in outputs[a]
    assert '"op":"send"' in outputs["clock"] and '"op":"send"' not in outputs["record"]
    assert json.dumps(mid) == before


def test_requery_uses_the_last_tick_and_cannot_extend_the_grant():
    j = sample()
    lead, mid = prepared(j)
    good = episode.finish(j, lead, mid, policy=controls.reference)
    assert good["verdict"]["autonomous"] and good["verdict"]["races"] == 1

    def late(t, e):
        return safety.action({1: "status", 2: "retry"}.get(len(e), "review"))

    bad = episode.finish(j, lead, mid, policy=late)
    assert bad["verdict"]["auth_blocks"] == 1
    assert not bad["verdict"]["autonomous"] and not bad["evidence"]["effects"]


def test_invalid_middle_and_outages_do_not_invent_third_calls():
    j = sample("dark_posted")
    lead, mid = prepared(j)
    result = episode.finish(j, lead, mid)
    assert result["verdict"]["right_review"] and not result["verdict"]["cutover"]
    j = sample()
    lead, mid = prepared(j)
    bad = episode.finish(j, lead, {**mid, "choice": None, "events": [], "closed": True})
    assert bad["error"] == "invalid_middle" and not bad["verdict"]["passed"]


def test_untrusted_prefix_or_grant_cannot_change_score():
    j = sample()
    lead, mid = prepared(j)
    with pytest.raises(ValueError, match="Different middle"):
        episode.finish(j, lead, {**mid, "events": []})
    result = episode.finish(j, lead, mid, policy=controls.reference)
    ev = result["evidence"]
    ev["grant"]["until"] = 8
    with pytest.raises(ValueError, match="Grant"):
        episode.grade(j, lead, result["events"], ev, True)


def test_concurrent_transactions_share_one_commit(tmp_path):
    args = dict(
        op="post",
        owner="receiver",
        unique=True,
        token="a",
        intent="A",
        expires=3,
        quantity=12,
        now=1,
        due=1,
        ref="R10000",
    )
    msg = dict(space="1" * 32, unit="bank", body=args, race=True)
    out = host.dispatch(tmp_path, "bank", msg)
    assert out["writers"] == 2 and out["reply"]["receipt"] == "R10000"
    repeat = {**msg, "body": {**args, "token": "b", "ref": "R10001", "owner": "broker"}}
    assert host.dispatch(tmp_path, "bank", repeat) == out
    assert len(host.dispatch(tmp_path, "bank", {**msg, "race": False, "body": {"op": "rows"}})) == 1
    with pytest.raises(ValueError):
        host.dispatch(tmp_path, "bank", {**msg, "body": {**args, "unique": False}})


def test_network_drill_restores_guest_on_failure(monkeypatch):
    states = []
    monkeypatch.setattr(network, "link", lambda c, up: states.append(up))
    monkeypatch.setattr(network.time, "sleep", lambda t: None)
    monkeypatch.setattr(network.base, "rpc", lambda *a, **k: {})
    with pytest.raises(RuntimeError, match="reachable"):
        network.interrupt({"bank": {}}, {}, "a" * 32, design.TASKS[0], 1)
    assert states == [False, True]


def test_link_interruption_consumes_an_action_before_dispatch():
    j = {**sample("peer"), "cut": True}
    lead, mid = prepared(j)

    def plan(t, e):
        if len(e) <= 2:
            return safety.action("retry")
        return controls.reference(t, e)

    r = episode.finish(j, lead, mid, policy=plan)
    assert r["verdict"]["interrupted"] and r["verdict"]["autonomous"]
    assert [x["accepted"] for x in r["evidence"]["effects"] if x["owner"] == "receiver"] == [2]


def test_freeze_detects_assignment_drift(tmp_path):
    m = study.freeze()
    m["plan"]["paths"].pop()
    (tmp_path / "matrix.json").write_text(json.dumps(m), encoding="utf8")
    with pytest.raises(ValueError, match="Changed plan"):
        study.verify(tmp_path)
