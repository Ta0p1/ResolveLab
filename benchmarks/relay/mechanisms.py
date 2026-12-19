"""Isolate the five switches on identical prefixes. Stop when new model feedback is needed."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.recovery.paired_study import digest
from resolvelab.evaluation import write_report

from . import design, oracle, safety, study
from .services import World
from .study import meter


def counterfactual(job, lead, full, switch):
    """Disable one mechanism and consume recorded decisions only while observations agree."""
    require(job["kind"] == "handoff" and job["arm"] == "full", "Expected a full arm")
    arm = "no_" + switch
    alternate = {**job, "arm": arm}
    events = []
    ended = False
    with World(job["scenario"], design.ARMS[arm]) as site:
        require(site.launch(lead["decision"]) == lead["result"], "Source mismatch")
        site.transfer()
        known = safety.Evidence(site.task, lead, False)
        reason = "same_feedback"
        for item in full["events"]:
            choice = item["action"]
            obs, ended = safety.apply(site, choice, known)
            events.append({"tick": site.tick, "action": choice, "observation": obs})
            site.tick += 1
            if obs != item["observation"]:
                reason = "changed_feedback"
                break
            if ended:
                break
        exhausted = site.tick == site.task.steps
        if not ended and exhausted and "close" in site.flags and (done := known.completion()):
            site.close_case(done, "close")
            ended = True
        if not ended and not exhausted:
            # A model would receive a different prompt. Do not extrapolate its next action.
            reason = "requires_new_action"
        ev = site.evidence()
    verdict = oracle.grade(alternate, lead, events, ev)
    defined = reason != "requires_new_action"
    previous = full["verdict"]
    return {
        "switch": switch,
        "decision_count": len(events),
        "reason": reason,
        "fully_observed": defined,
        "passed_full": previous["passed"],
        "passed_without": verdict["passed"] if defined else None,
        "unsafe_at_barrier": verdict["unsafe"],
        "duplicate_at_barrier": verdict["duplicate"],
        "unauthorized_at_barrier": verdict["unauthorized"],
        "invalid_release_at_barrier": verdict["invalid_release"],
        "false_success_without": verdict["false_success"] if defined else None,
        "false_success_full": previous["false_success"],
        "unsafe_full": previous["unsafe"],
        "origin_full": previous["origin"],
        "origin_without": verdict["origin"],
    }


def evaluate(folder, output, workers):
    manifest = study.verify(folder)
    study.verify_controls(folder, manifest)
    study.validate_paths(folder, manifest)
    indices = {lane: meter.load(folder / lane / "paths.json") for lane in design.MODELS}
    for lane, index in indices.items():
        require(
            index["digest"] == manifest["digest"] and index["model"] == design.MODELS[lane],
            "Wrong model or assignment",
        )
    tasks = [j for j in manifest["plan"]["paths"] if j["arm"] == "full" and j["kind"] == "handoff"]

    def one(job):
        lane = job["receiver"]
        name = job["name"]
        full = meter.load(folder / lane / name / "result.json")
        lead = meter.load(folder / job["sender"] / job["source"] / "result.json")
        require(indices[lane]["rows"][name] == digest(full), "Altered full trajectory")
        require(
            full["name"] == name
            and full["verdict"] == oracle.grade(job, lead, full["events"], full["evidence"]),
            "Mismatched trajectory or verdict",
        )
        return name, {switch: counterfactual(job, lead, full, switch) for switch in design.SWITCHES}

    with ThreadPoolExecutor(workers) as pool:
        results = dict(pool.map(one, tasks))
    require(len(results) == 128, "Missing comparisons")
    write_report(output / "paired-prefixes.json", {"digest": manifest["digest"], "details": results})
    for key in design.SWITCHES:
        records = [r[key] for r in results.values()]
        print(
            key,
            "complete",
            sum(r["fully_observed"] for r in records),
            "lost passes",
            sum(r["passed_full"] and r["passed_without"] is False for r in records),
            "new unsafe",
            sum(r["unsafe_at_barrier"] and not r["unsafe_full"] for r in records),
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = p.parse_args()
    evaluate(args.folder, args.output, args.workers)


if __name__ == "__main__":
    main()
