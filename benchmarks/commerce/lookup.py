"""Exploratory ownership panel. Add a reference count to successful ledger responses."""

import argparse
import sys
from contextlib import nullcontext
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.proxy.agent import ModelAgent
from resolvelab.proxy.server import ProxyServer

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import design, episode, races, study
from benchmarks.recovery.run_recovery import CURRENCY, live_lock, load


class ScopedLedger(races.Race):
    def dispatch(self, req):
        status, body = super().dispatch(req)
        if req.method == "GET" and status == 200 and "entries" in body:
            matches = [row["id"] for row in body["entries"] if row["ref"] == self.ref]
            body = {
                **body,
                "lookup": {"ref": self.ref, "accepted_count": len(matches), "matching_ids": matches},
            }
        return status, body


def panel():
    parent = races.frozen()
    definition = {**parent["plan"], "version": "ownership-lookup/1", "parent": parent["digest"]}
    matrix = study.freeze(definition)
    matrix["sources"]["lookup"] = design.digest(Path(__file__).read_text(encoding="utf8"))
    matrix["digest"] = design.digest([matrix["plan"], matrix["sources"]])
    return matrix


def run(job, provider):
    case = job["case"]
    world = ScopedLedger(case)
    agent = ModelAgent(provider, max_steps=design.STEPS)
    with ProxyServer(world) as server, episode.Client(server.url, world) as client:
        agent(
            client,
            races.TASK.format(**case),
            races.API.format(**case) + (races.HINT if job["guided"] else ""),
        )
    evidence = world.evidence()
    return {
        "name": job["name"],
        "messages": agent.messages,
        "decisions": agent.decisions,
        "error": agent.error,
        "evidence": evidence,
        "verdict": races.grade(case, evidence),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["prepare", "live", "replay"])
    p.add_argument("folder", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--model", choices=list(CURRENCY))
    p.add_argument("--cap-cents", type=int)
    args = p.parse_args()
    matrix = panel()
    path = args.folder / "matrix.json"
    if args.mode == "prepare":
        if path.exists():
            p.error("Use a new output folder")
        write_report(path, matrix)
        print(matrix["digest"], len(matrix["plan"]["jobs"]))
        return
    if load(path) != matrix or not args.model:
        p.error("Matrix mismatch or missing model")
    folder = args.folder / args.model
    live = args.mode == "live"
    if live and not args.cap_cents:
        p.error("Provide --cap-cents")
    with live_lock(folder) if live else nullcontext():
        study.execute(matrix, folder, args.model, args.workers, args.cap_cents if live else None, run)


if __name__ == "__main__":
    main()
