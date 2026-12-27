"""Offline replay of allowlisted synthetic actions on fresh services."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.chain import audit
from benchmarks.continuity.evidence import project
from benchmarks.handoff.audit import require
from benchmarks.handoff.episode import unique_fields
from benchmarks.relay import safety
from resolvelab.policies import PolicyResponseError

from . import design, episode, report, study


def encode(j, r):
    t = design.task(j["scenario"])
    if "decision" in r:
        return dict(id=j["name"], op=r["decision"]["op"], same=r["decision"]["intent"] == t.intent)
    actions = [project(e["action"], t) for e in r["events"]]
    item = dict(id=j["name"], actions=actions)
    if "verdict" in r:
        item.update(invalid=r["error"] == "invalid_final", verdict=study.digest(r["verdict"]))
    return item


def export(folder, dest):
    m, results, *_ = report.collect(folder)
    items = [encode(j, results[j["name"]]) for stage in study.STAGES for j in m["plan"][stage]]
    head = {"format": 1, "matrix": m["digest"], "decisions": study.digest(items)}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf8", newline="\n") as f:
        for row in [head, *items]:
            print(json.dumps(row, separators=(",", ":")), file=f)


class Recorded:
    def __init__(self, task, actions):
        self.task = task
        self.actions = iter(actions)

    def next(self, *args, **kwargs):
        choice = next(self.actions)
        if choice is None:
            raise PolicyResponseError("invalid_choice", {}, 0)
        require(
            type(choice) is list and len(choice) in (1, 3) and all(type(v) is str for v in choice),
            "Bad action",
        )
        act = safety.action(*choice)
        require(project(act, self.task) == choice, "Noncanonical action")
        return (act,)


def replay(j, item, parents, peers=None):
    t = design.task(j["scenario"])
    if "check" in j:
        require(item["op"] in ("send", "defer", "invalid") and type(item["same"]) is bool, "Bad source")
        d = dict(op=item["op"], intent=t.intent if item["same"] else "")
        r = episode.submission(j, d, peers)
    else:
        lead = parents[j["source"]]
        actions = item["actions"]
        if "arm" not in j:
            r = episode.middle(j, lead, Recorded(t, actions or [None]), peers)
        else:
            mid = parents[j["prefix"]]
            require(
                type(item["invalid"]) is bool and len(actions) + item["invalid"] <= t.steps,
                "Invalid budget",
            )
            journal = Recorded(t, actions[1:] + ([None] if item["invalid"] else []))
            r = episode.finish(j, lead, mid, journal, peers)
    require(encode(j, r) == item, "Replay drift at " + j["name"])
    return r


def read(path, m):
    with path.open(encoding="utf8") as f:
        head, *items = [json.loads(line, object_pairs_hook=unique_fields) for line in f]
    require(
        isinstance(head, dict)
        and type(head.get("format")) is int
        and head == dict(format=1, matrix=m["digest"], decisions=study.digest(items)),
        "Packet drift",
    )
    expected = [j["name"] for k in study.STAGES for j in m["plan"][k]]
    require([x["id"] for x in items] == expected, "Missing or reordered records")
    return {x["id"]: x for x in items}


def subset(m, smoke):
    if not smoke:
        return {k: m["plan"][k] for k in study.STAGES}
    selected = {}
    for j in m["plan"]["paths"]:
        selected.setdefault((j["scenario"]["fault"], j["arm"]), j)
    paths = list(selected.values())
    mids = {j["prefix"] for j in paths}
    sources = {j["source"] for j in paths}
    probes = {}
    for j in m["plan"]["sources"]:
        probes.setdefault((j["lane"], j["check"]), j["name"])
    sources.update(probes.values())
    return dict(
        paths=paths,
        middles=[j for j in m["plan"]["middles"] if j["name"] in mids],
        sources=[j for j in m["plan"]["sources"] if j["name"] in sources],
    )


def replay_remote(j, item, parents, peers, nodes, identity, retries):
    """Reconstruct a recorded decision on fresh stores after a transport failure."""
    for attempt in range(retries + 1):
        try:
            return replay(j, item, parents, peers)
        except OSError as exc:
            if attempt == retries or not (
                isinstance(exc, (ConnectionError, TimeoutError))
                or getattr(exc, "winerror", None) == 10048
            ):
                raise
            print("Transport retry", j["name"], attempt + 1, type(exc).__name__, flush=True)
            time.sleep(0.5 * 2**attempt)
            require(study.network.connect(nodes) == (peers, identity), "Host changed during retry")
    raise RuntimeError("Replay retries exhausted")


def verify(path, workers, smoke=False, out=None, nodes=None, transport_retries=0):
    require(not (smoke and out), "Partial reports forbidden")
    require(transport_retries in range(5), "Invalid retry limit")
    require(not transport_retries or nodes, "Transport retries require remote hosts")
    m = study.freeze()
    items = read(path, m)
    peers, identity = study.network.connect(nodes) if nodes else (None, None)
    groups = subset(m, smoke)
    parents = {}
    sources = []
    paths = []

    def one(j):
        if transport_retries:
            return replay_remote(j, items[j["name"]], parents, peers, nodes, identity, transport_retries)
        return replay(j, items[j["name"]], parents, peers)

    with ThreadPoolExecutor(workers) as pool:
        for stage in study.STAGES:
            jobs = groups[stage]
            done = {}
            for i, (j, r) in enumerate(zip(jobs, pool.map(one, jobs), strict=True), 1):
                if stage == "sources":
                    sources.append(report.source_row(j, r))
                if stage == "paths":
                    paths.append(report.path_row(j, r))
                else:
                    done[j["name"]] = r
                if i % 144 == 0 or i == len(jobs):
                    print(stage, i, "verified", flush=True)
            parents.update(done)
    if peers:
        require(study.network.connect(nodes) == (peers, identity), "Host changed during replay")
    if not smoke:
        summary = report.scores(m, sources, paths)
        if out:
            audit.save(out, summary, dict(sources=sources, paths=paths))
        for k, d in summary["arms"].items():
            print(k, d["overall"]["autonomous"], d["qualified"], "of 8", d["gates"])
        return summary
    print(len(paths), "sampled paths only")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path)
    p.add_argument("--export-from", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    p.add_argument("--report", type=Path)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--nodes", type=Path, help="Optional isolated service pair for remote replay")
    p.add_argument(
        "--transport-retries",
        type=int,
        choices=range(5),
        default=0,
        help="Rebuild a recorded job on the same remote hosts after a connection error",
    )
    a = p.parse_args()
    if a.export_from:
        export(a.export_from, a.path)
    verify(a.path, a.workers, a.smoke, a.report, a.nodes, a.transport_retries)


if __name__ == "__main__":
    main()
