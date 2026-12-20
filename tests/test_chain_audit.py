"""Adversarial checks for receipt accounting, paired analyses and public exports."""

import json

import pytest

from benchmarks.chain import audit, design, episode, evidence, stream, study
from benchmarks.relay.safety import action


@pytest.mark.parametrize(
    "stamp,low",
    [
        ("2026-12-21T00:59:59+00:00", True),
        ("2026-12-21T01:00:00+00:00", False),
        ("2026-12-21T04:00:00+00:00", True),
        ("2026-12-21T06:00:00+00:00", False),
        ("2026-12-21T10:00:00+00:00", True),
        ("2026-12-20T01:00:00+00:00", True),
    ],
)
def test_beijing_billing_windows(stamp, low):
    assert audit.off_peak(stamp) is low


def test_paid_request_is_unique_even_across_arms():
    seen = set()
    bill = {
        "model": "deepseek-flash",
        "time": "2026-12-21T00:15:00+00:00",
        "id_hash": "a" * 64,
        "parsed": {
            "reported_model": "deepseek-flash",
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": 60,
        },
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "prompt_cache_hit_tokens": 60},
        "seconds": 1,
        "charge": 242400,
    }
    value = audit.cost([bill], "flash", seen)
    assert value["estimated_nano"] == 121200
    with pytest.raises(ValueError, match="repeated"):
        audit.cost([bill], "flash", seen)
    with pytest.raises(ValueError, match="Naive"):
        audit.off_peak("2026-12-21T00:00:00")


def test_matched_analysis_rejects_changed_middle_and_duplicate_rows():
    rows = [
        dict(
            prefix=f,
            receiver="sol",
            scenario=f,
            sent=True,
            first_event="status",
            task=f,
            needs_review=False,
            cut=False,
            fault="peer",
            autonomous=True,
        )
        for f in "ABC"
    ]
    altered = [{**r, "autonomous": False} for r in rows]
    c = audit.compare(rows, altered)
    assert c["gains"] == 3 and c["losses"] == 0 and c["n"] == 3
    with pytest.raises(ValueError, match="Duplicate"):
        audit.compare(rows, rows * 2)
    with pytest.raises(ValueError, match="Prefix mismatch"):
        audit.compare(rows, [{**r, "first_event": "wait"} for r in rows])


def test_stream_moves_only_the_observed_turn():
    job = next(j for j in design.plan()["paths"] if j["arm"] == "record")
    lead = {"result": {"status": "502, outcome unknown"}, "decision": {"op": "send"}}
    event = {
        "action": action("status"),
        "observation": {
            "state": "absent",
            "authority_at_next_action": 3,
            "authorized_at_next_action": True,
        },
        "tick": 0,
    }
    before = episode.instructions(job, lead, [event])
    saved = json.dumps(before)
    after = stream.transform(before)
    assert json.dumps(before) == saved
    assert after[:2] == before[:2]
    assert json.loads(after[3]["content"]) == event["action"] and after[3]["role"] == "assistant"
    assert '"authority_at_this_action":3' in after[4]["content"]
    assert '"read_only_events"' not in after[2]["content"]
    assert '"op":"send"' not in str(after)
    with pytest.raises(ValueError):
        stream.transform(after)


def test_supplement_is_distinct_and_preserves_assignments():
    base = study.freeze()
    extension = stream.manifest(base)
    paths = stream.combined(base)["plan"]["paths"]
    assert len({j["name"] for j in paths}) == 3072
    assert base["digest"] == extension["primary_matrix"] != extension["digest"]
    assert len(base["plan"]["paths"]) == 2304
    assert sum(j["cut"] for j in extension["paths"]) == 8
    assert {j["prefix"] for j in extension["paths"]} == {m["name"] for m in base["plan"]["middles"]}


@pytest.mark.parametrize("fault", ["late", "skew", "redelivery", "split", "dark_missing"])
def test_regrade_on_fresh_local_ledger(fault):
    s = next(x for x in design.conditions() if x["fault"] == fault)
    j = {"name": "fixture", "kind": "handoff", "scenario": s, "cut": False}
    r = study.fixture(s)
    record = evidence.encode(j, r)
    assert evidence.replay(j, record) == r["verdict"]
    record["verdict"] = "bad"
    with pytest.raises(ValueError, match="drift"):
        evidence.replay(j, record)


def test_public_row_uses_only_final_decisions_and_matches_timing():
    job = next(j for j in design.plan()["paths"] if j["scenario"]["fault"] == "skew")
    result = study.fixture(job["scenario"])
    row = evidence.replay_row(job, evidence.encode(job, result))
    assert row["calls"] == len(result["events"]) - 1
    assert row["first_event"] == study.digest(result["events"][:1])
    assert row["triple"] == "-".join(job[k] for k in ("sender", "middle", "receiver"))
    assert row["last_chance"] and row["autonomous"] and not row["format_errors"]
    assert audit.counts([row])["eligible_sent"] == 1


def test_first_event_digest_preserves_observations_and_ignores_unused_status_arguments():
    s = next(design.conditions())
    first = {"action": action("status"), "tick": 0, "observation": {"state": "absent"}}
    predicted = {**first, "action": action("status", "unused", "unused")}
    expected = study.digest([first])
    assert audit.first_event_hash(s, [predicted]) == expected
    assert audit.first_event_hash(s, [{**first, "observation": {}}]) != expected
    assert audit.first_event_hash(s, [{**first, "action": action("retry")}]) != expected
    assert audit.first_event_hash(s, []) == study.digest([])
    assert predicted["action"]["ref"] == "unused"


def test_no_public_report_for_partial_replay(tmp_path):
    with pytest.raises(ValueError, match="complete replay"):
        evidence.verify(tmp_path / "input", smoke=True, report=tmp_path / "partial")
    assert not (tmp_path / "partial").exists()


def test_replay_does_not_accept_hidden_actions_or_changed_sender():
    with pytest.raises(ValueError):
        evidence.decision(["status", "extra", "private"], design.TASKS[0])
    jobs = [
        {
            "name": k,
            "source": "s",
            "prefix": "m",
            "arm": "record",
            "scenario": {"fault": "skew"},
            "cut": False,
        }
        for k in ("left", "right")
    ]
    matrix = {"digest": "fake", "plan": {"paths": jobs}}
    items = [{"id": j["name"], "sent": True, "actions": [["status"]]} for j in jobs]
    items[0]["sent"] = False
    with pytest.raises(ValueError, match="Sender mismatch"):
        evidence.select(matrix, evidence.header(matrix, items), items, False)
    items[0]["sent"] = True
    items[0]["actions"] = [["wait"]]
    with pytest.raises(ValueError, match="Middle mismatch"):
        evidence.select(matrix, evidence.header(matrix, items), items, False)


def test_unsettled_decision_never_retries(monkeypatch, tmp_path):
    class Journal:
        folder = tmp_path
        problem = None
        index = 1

    (tmp_path / "call-01.json").write_text('{"reserved":123}', encoding="utf8")

    def lost(*args):
        raise ConnectionResetError()

    monkeypatch.setattr(study, "run_one", lost)
    with pytest.raises(ValueError, match="Unsettled"):
        study.recover(tmp_path, "paths", {"name": "j"}, Journal(), {"bank": {}}, None)
