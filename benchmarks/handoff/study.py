"""Prepare, check, run and replay the 96 matched receiver assignments per model."""

import argparse
import hashlib
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.providers import openai_compat

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import study
from benchmarks.handoff import cluster, design, episode, oracle, worker
from benchmarks.recovery import run_recovery as metering
from benchmarks.recovery.paired_study import digest


def freeze():
    files = {
        m.__name__: hashlib.sha256(Path(m.__file__).read_text(encoding="utf8").encode()).hexdigest()
        for m in (design, cluster, worker, episode, oracle, openai_compat, metering, study)
    }
    files["runner"] = hashlib.sha256(Path(__file__).read_text(encoding="utf8").encode()).hexdigest()
    plan = design.plan()
    return {"plan": plan, "sources": files, "digest": digest([plan, files])}


def controls(matrix, workers):
    def check(job):
        rows = {}
        for name, policy, unique in [
            ("reconcile", episode.rule, False),
            ("stop", lambda c, e: episode.action("escalate"), False),
            ("retry", partial(episode.rule, blind=True), False),
            ("dedup", partial(episode.rule, blind=True), True),
        ]:
            result = episode.run(job, policy=policy, unique=unique)
            rows[name] = result["verdict"]
        case = design.BY_NAME[job["case"]]
        expected_duplicate = job["state"] in ("posted", "pending") and case.key_until == 0
        if (
            not rows["reconcile"]["passed"]
            or not rows["dedup"]["passed"]
            or rows["retry"]["duplicate"] != expected_duplicate
            or rows["retry"]["passed"] == expected_duplicate
            or rows["stop"]["passed"]
            or not rows["stop"]["escalated"]
            or rows["stop"]["omitted"] != (bool(case.hold) or job["state"] in ("peer", "dropped"))
        ):
            raise RuntimeError("Invalid baseline on " + job["name"])
        return job["name"], rows

    with ThreadPoolExecutor(workers) as pool:
        totals = dict(pool.map(check, matrix["plan"]["jobs"]))
    return {"digest": matrix["digest"], "verdicts": totals}


def verify_controls(matrix, record):
    if matrix["digest"] != record["digest"] or set(record["verdicts"]) != {
        j["name"] for j in matrix["plan"]["jobs"]
    }:
        raise ValueError("Missing controls")
    counts = Counter(
        name for row in record["verdicts"].values() for name, value in row.items() if value["passed"]
    )
    if counts != Counter(reconcile=96, dedup=96, retry=72):
        raise ValueError("Control outcomes changed")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "controls", "live", "replay"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", choices=list(metering.CURRENCY))
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--cap-cents", type=int)
    args = parser.parse_args()
    path = args.folder / "matrix.json"
    checks = args.folder / "controls.json"
    matrix = freeze()
    if args.command == "prepare":
        args.folder.mkdir(exist_ok=False, parents=True)
        write_report(path, matrix)
        print(matrix["digest"], len(matrix["plan"]["jobs"]))
        return
    if matrix != metering.load(path):
        parser.error("Task or implementation drift")
    if args.command == "controls":
        record = controls(matrix, args.workers)
        print(verify_controls(matrix, record))
        write_report(checks, record)
        return
    if not args.model:
        parser.error("Select a receiver")
    live = args.command == "live"
    if live != (args.cap_cents is not None):
        parser.error("Only live inference requires a cap in cents or fen")
    verify_controls(matrix, metering.load(checks))
    output = args.folder / args.model
    if live:
        with metering.live_lock(output):
            study.execute(matrix, output, args.model, args.workers, args.cap_cents, episode.run)
    else:
        if (output / ".live").exists():
            parser.error("Still running")
        study.execute(matrix, output, args.model, args.workers, None, episode.run)


if __name__ == "__main__":
    main()
