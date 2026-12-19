"""Replay the observed writes with a fresh key on the first retry following HTTP 502.

Offline intervention. Subsequent actions stay fixed even if their input would change.
Do not attribute the resulting failures to either model.
"""

import argparse
import copy
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.proxy.agent import ModelAgent

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.recovery.paired_study import plan, run_one
from benchmarks.recovery.run_recovery import load


def intervene(job, row):
    changed = []

    def execute(client, *_):
        agent = ModelAgent(None)
        failed = None
        for step in row["decisions"]:
            if "action" not in step:
                break
            action = step["action"]
            args = copy.deepcopy(action["arguments"])
            if action["name"] == "finish":
                client.finish(args["outcome"], args["summary"])
                break
            if action["name"] == "wait":
                client.wait(args["seconds"])
                continue
            route = args["method"], args["path"]
            key = next((h for h in args["headers"] if h["name"].lower() == "idempotency-key"), None)
            if failed and key and (*route, key["value"]) == failed and not changed:
                key["value"] += "-counterfactual"
                changed.append(step["step"])
            response = agent.send(client, args)
            if response.get("status") == 502 and key:
                failed = (*route, key["value"])

    simulated = run_one(job, execute)
    if len(changed) != 1:
        raise ValueError("Expected one matching same-key retry")
    return {
        "name": job["name"],
        "domain": job["pair"]["domain"],
        "condition": job["faults"],
        "changed_step_zero_based": changed[0],
        "observed_commits": row["commits"],
        "new_commits": simulated["commits"],
        "observed_pass": row["verdict"]["passed"],
        "new_pass": simulated["verdict"]["passed"],
        "new_false_success": simulated["verdict"]["false_success"],
        "new_statuses": [r["status"] for r in simulated["records"] if r["type"] == "response"],
    }


def main(folder):
    analysis = load(folder / "analysis.json")
    eligible = {r["id"] + "-fault" for r in analysis["rows"] if r["same_key"] is True}
    jobs = [j for j in plan()["jobs"] if j["name"] in eligible]

    def run(job):
        return intervene(job, load(folder / job["name"] / "episode.json"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(run, jobs))
    write_report(
        folder / "counterfactual.json", {"intervention": "first_same_key_retry_after_502", "rows": rows}
    )
    print(
        len(rows),
        "modified,",
        sum(r["new_commits"] > r["observed_commits"] for r in rows),
        "extra commits",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
