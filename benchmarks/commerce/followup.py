"""Exploratory, post-run interventions. Keep the original matrix and receipts read-only."""

import argparse
import sys
from contextlib import nullcontext
from pathlib import Path

from resolvelab.commerce import Commerce
from resolvelab.evaluation import write_report
from resolvelab.guarded_commerce import GuardedCommerce
from resolvelab.proxy.agent import ModelAgent
from resolvelab.proxy.server import ProxyServer

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import design, episode, oracle, study
from benchmarks.recovery.run_recovery import CURRENCY, live_lock, load

CLARIFY = """
The ledger path takes no query parameters. Its entries array contains every ref on the order.
An empty array means there are no accepted entries. Only the listed endpoints exist."""


def panel(parent):
    study.verify(parent)
    selected = []
    for j in parent["plan"]["jobs"]:
        template = parent["plan"]["templates"][j["template"]]
        if j["case"]["domain"] == "checkout" and any(f["mode"] == "delay" for f in template["script"]):
            variant = "guard"
        elif j["case"]["domain"] == "refund" and j["holdout"]:
            variant = "contract"
        else:
            continue
        selected.append({**j, "variant": variant})
    if not selected:
        raise ValueError("No qualifying jobs")
    definition = {
        "version": "exploratory/1",
        "parent": parent["digest"],
        "jobs": selected,
        "schema": design.action_schema(),
        "clarification": CLARIFY,
    }
    matrix = study.freeze(definition)
    for file in (Path(__file__), Path(study.commerce.__file__).with_name("guarded_commerce.py")):
        matrix["sources"][file.name] = design.digest(file.read_text(encoding="utf8"))
    matrix["digest"] = design.digest([matrix["plan"], matrix["sources"]])
    return matrix


def run(job, provider):
    case = job["case"]
    guard = job["variant"] == "guard"
    world = GuardedCommerce(case) if guard else Commerce(case)
    task, api = design.materials(case, job["guided"])
    agent = ModelAgent(provider, max_steps=design.STEPS)
    with ProxyServer(world) as server, episode.Client(server.url, world) as client:
        agent(client, task, api if guard else api + CLARIFY)
    evidence = world.evidence()
    return {
        "name": job["name"],
        "messages": agent.messages,
        "decisions": agent.decisions,
        "error": agent.error,
        "evidence": evidence,
        "verdict": oracle.grade(case, evidence),
    }


def fixed_actions(job, original):
    """Replay a fixed action sequence with only the service guard enabled."""
    world = GuardedCommerce(job["case"])
    agent = ModelAgent(None)
    with ProxyServer(world) as server, episode.Client(server.url, world) as client:
        for row in original["decisions"]:
            if "action" not in row:
                break
            action = row["action"]
            args = action["arguments"]
            if action["name"] == "http":
                agent.send(client, args)
            elif action["name"] == "wait":
                client.wait(args["seconds"])
            else:
                client.finish(args["outcome"], args["summary"])
    evidence = world.evidence()
    return {
        "name": job["name"],
        "before": original["verdict"],
        "after": oracle.grade(job["case"], evidence),
        "blocks": [e for e in evidence["events"] if e["event"] == "guard"],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["prepare", "fixed", "live", "replay"])
    p.add_argument("parent", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--model", choices=list(CURRENCY))
    p.add_argument("--cap-cents", type=int)
    args = p.parse_args()
    primary = load(args.parent / "matrix.json")
    matrix = panel(primary)
    path = args.folder / "matrix.json"
    if args.mode == "prepare":
        if path.exists():
            p.error("Use a new folder")
        write_report(path, matrix)
        print(len(matrix["plan"]["jobs"]), matrix["digest"])
        return
    if load(path) != matrix or not args.model:
        p.error("Matrix changed or missing model")
    if args.mode == "fixed":
        source = args.parent / args.model
        rows = []
        for j in primary["plan"]["jobs"]:
            row = load(source / j["name"] / "episode.json")
            if row["verdict"]["duplicates"] or row["verdict"]["unsafe_retries"]:
                rows.append(fixed_actions(j, row))
        write_report(args.folder / (args.model + "-fixed.json"), {"rows": rows})
        print("Replayed", len(rows), "duplicate-risk episodes")
        return
    live = args.mode == "live"
    if live and not args.cap_cents:
        p.error("Live requires --cap-cents")
    folder = args.folder / args.model
    with live_lock(folder) if live else nullcontext():
        study.execute(matrix, folder, args.model, args.workers, args.cap_cents if live else None, run)


if __name__ == "__main__":
    main()
