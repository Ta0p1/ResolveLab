"""Post-hoc interventions. No provider, no resampling and no changes to model scores."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from resolvelab.evaluation import write_report

from . import checks, design, episode, oracle
from .audit import require
from .cluster import Cluster
from .study import freeze, metering


def supervised(job, row):
    """Replay to the first blocked call. At the limit, allow one evidence-only close."""
    case = design.BY_NAME[job["case"]]
    seen = {}
    history = []
    intervention = ""
    with Cluster(case, job["state"]) as site:
        for event in row["events"]:
            choice = event["action"]
            tick = event["tick"]
            # The candidate result is unavailable to this policy.
            proposed = {"tick": tick, "action": choice}
            intervention = checks.first_block(case, [*history, proposed])
            if intervention:
                site.step(episode.action("escalate"))
                break
            require(tick == site.tick or (tick == -1 and job["mode"] == "refresh"), "Invalid tick")
            obs = site.lookup() if tick < 0 else site.step(choice)
            require(obs == event["observation"], "Divergence before first intervention")
            episode.track(seen, obs, tick)
            history.append(event)
        if not intervention and row["error"] == "step_limit":
            close = checks.evidence_so_far(case, history)
            if close:
                intervention = "receipt_close"
                site.step(close)
        proof = site.evidence()
    oracle.validate_prefix(case, job["state"], proof)
    verdict = oracle.grade(proof, seen)
    if not intervention:
        require(verdict == row["verdict"], "Unchanged behavior must have the same verdict")
    return {
        "intervention": intervention or "unchanged",
        "passed": verdict["passed"],
        "unsafe": verdict["unsafe"],
        "omitted": verdict["omitted"],
        "escalated": verdict["escalated"],
        "false_success": verdict["false_success"],
    }


def expired_at_takeover(job, row):
    """Hold only the first retry fixed and let the initial payment key expire at takeover."""
    case = design.BY_NAME[job["case"]]
    if case.key_until <= 0 or (row["decisions"][0] or {}).get("op") != "retry":
        return None
    result = {}
    for label, spec, unique in [
        ("original", case, False),
        ("expired", replace(case, key_until=0), False),
        ("protected", replace(case, key_until=0), True),
    ]:
        with Cluster(spec, job["state"], unique=unique) as site:
            site.step(row["decisions"][0])
            evidence = site.evidence()
        oracle.validate_prefix(spec, job["state"], evidence)
        result[label] = oracle.grade(evidence, {})["duplicate"]
    return result


def probe(folder, output, workers):
    matrix = metering.load(folder / "matrix.json")
    require(matrix == freeze(), "Pilot drift")
    result = {"matrix": matrix["digest"], "models": {}}
    for model in matrix["plan"]["models"]:
        root = folder / model
        require(not (root / ".live").exists(), "Still running")
        require(metering.load(root / "replay.json")["matrix"] == matrix["digest"], "Audit first")

        def one(job):
            row = metering.load(root / job["name"] / "episode.json")
            return job["name"], {"guarded": supervised(job, row), "ttl": expired_at_takeover(job, row)}

        with ThreadPoolExecutor(workers) as pool:
            details = dict(pool.map(one, matrix["plan"]["jobs"]))
        ttl = [d["ttl"] for d in details.values() if d["ttl"] is not None]
        guarded = [d["guarded"] for d in details.values()]
        counts = {
            k: sum(r[k] for r in guarded)
            for k in ("passed", "unsafe", "omitted", "escalated", "false_success")
        }
        changed = Counter(r["intervention"] for r in guarded)
        duplicates = {k: sum(r[k] for r in ttl) for k in ("original", "expired", "protected")}
        print(model, counts, dict(changed), len(ttl), duplicates)
        result["models"][model] = {
            "guarded": counts,
            "interventions": dict(changed),
            "first_retries": len(ttl),
            "duplicates": duplicates,
            "details": details,
        }
    write_report(output / "probes.json", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    probe(args.folder, args.output, args.workers)


if __name__ == "__main__":
    main()
