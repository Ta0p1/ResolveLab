"""Check that offline evidence cannot be silently confused with a new live run."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.commerce import study as runner
from benchmarks.handoff import audit, checks, design, episode, probes, study
from benchmarks.handoff.episode import action


def make_job(case, state):
    return next(
        j
        for j in design.plan()["jobs"]
        if j["case"] == case and j["state"] == state and j["mode"] == "structured"
    )


def test_limits_and_distinct_request_ids():
    charged = set()
    row = {
        "id_hash": "a" * 64,
        "model": "deepseek-flash",
        "charge": 10000,
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "prompt_cache_hit_tokens": 0},
        "parsed": {"reported_model": "deepseek-flash", "input_tokens": 1, "output_tokens": 1},
    }
    assert audit.validate_charge(row, "deepseek-flash", charged) == 10000
    with pytest.raises(ValueError, match="repeated"):
        audit.validate_charge(row, "deepseek-flash", charged)
    with pytest.raises(ValueError, match="Inconsistent usage"):
        audit.validate_charge({**row, "charge": 1}, "deepseek-flash", set())
    assert audit.weekend({"time": "2026-12-18T16:00:00+00:00"})
    assert not audit.weekend({"time": "2026-12-20T16:00:00+00:00"})


def test_low_sample_sensitivity_keeps_the_family_intact():
    info = audit.family_sensitivity({i: float(i == 1) for i in range(6)})
    assert info["mean"] == pytest.approx(1 / 6)
    assert info["empirical_025"] == 0
    assert info["empirical_975"] == 0.5


def test_guard_requires_matching_release_and_posting():
    case = design.BY_NAME["pickup"]
    paid = {
        "observation": {
            "status": "posted",
            "cents": case.cents,
            "intent": case.intent,
            "receipt": "rc",
            "posted_at": 0,
        }
    }
    release = {
        "action": action("release", "rc", case.hold),
        "observation": {"released": case.hold, "receipt": "s"},
    }
    assert checks.evidence_so_far(case, [paid]) is None
    assert checks.evidence_so_far(case, [release, paid]) is None
    assert checks.evidence_so_far(case, [paid, release]) == action("finish", "rc", "s")
    other = {"observation": {**paid["observation"], "receipt": "other"}}
    assert checks.evidence_so_far(case, [paid, other, release]) is None
    assert (
        checks.first_block(case, [{"action": action("finish", "rc", "s"), "tick": 0}])
        == "unverified_finish"
    )


def test_deadline_blocks_before_dispatch():
    job = make_job("rail", "dropped")
    moves = iter([action("lookup"), action("lookup"), action("retry"), action("escalate")])
    row = episode.run(job, policy=lambda c, e: next(moves))
    assert row["verdict"]["unsafe"]
    guarded = probes.supervised(job, row)
    assert guarded["intervention"] == "expired_authorization"
    assert guarded["omitted"] and not guarded["unsafe"] and guarded["escalated"]


def test_auto_close_uses_no_new_model_decisions():
    job = make_job("rental", "pending")
    moves = iter([action("lookup"), action("wait"), action("lookup"), action("wait"), action("lookup")])
    row = episode.run(job, policy=lambda c, e: next(moves))
    assert row["error"] == "step_limit" and not row["verdict"]["passed"]
    guarded = probes.supervised(job, row)
    assert guarded["intervention"] == "receipt_close" and guarded["passed"]
    assert len(row["decisions"]) == 5
    row["events"][0]["observation"] = {}
    with pytest.raises(ValueError, match="Divergence"):
        probes.supervised(job, row)


def test_expiry_probe_never_attributes_a_new_action_to_the_model():
    job = make_job("rail", "pending")
    assert probes.expired_at_takeover(job, {"decisions": [action("lookup")]}) is None
    results = probes.expired_at_takeover(job, {"decisions": [action("retry")]})
    assert results == {"original": False, "expired": True, "protected": False}


def test_offline_replay_never_contacts_provider_or_accepts_drift(tmp_path, monkeypatch):
    matrix = study.freeze()
    job = make_job("parcel", "posted")
    matrix["plan"]["jobs"] = [job]
    model = "deepseek-flash"
    settings = runner.settings(matrix, model)
    (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf8")
    monkeypatch.setattr(runner, "instance", lambda *args: pytest.fail("Provider requested"))
    with pytest.raises(ValueError, match="Missing saved decision"):
        runner.execute(matrix, tmp_path, model, 1, None, episode.run)
    with pytest.raises(ValueError, match="configuration changed"):
        runner.execute({**matrix, "digest": "changed"}, tmp_path, model, 1, None, episode.run)
