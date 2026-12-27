"""Regrade public action records on fresh local services without provider clients."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.continuity.evidence import project
from benchmarks.handoff.audit import require
from benchmarks.handoff.episode import unique_fields
from benchmarks.relay import safety

from . import audit, design, episode, network, stream, study


def encode(job, result):
    t = design.task(job["scenario"])
    v = result["verdict"]
    return {
        "id": job["name"],
        "sent": v["sent"],
        "actions": [project(e["action"], t) for e in result["events"]],
        "invalid": result["error"] in ("invalid_middle", "invalid_final"),
        "verdict": study.digest(v),
    }


def decision(raw, t):
    require(
        type(raw) is list and len(raw) in (1, 3) and all(isinstance(v, str) for v in raw),
        "Bad action record",
    )
    item = safety.action(*raw)
    require(project(item, t) == raw, "Noncanonical action")
    return item


def replay(job, item):
    return _replay(job, item)[0]


def _replay(job, item):
    require(
        item["id"] == job["name"] and type(item["sent"]) is bool and type(item["invalid"]) is bool,
        "Bad assignment",
    )
    actions = item["actions"]
    t = design.task(job["scenario"])
    require(len(actions) + int(item["invalid"]) <= t.steps, "Exceeded action budget")
    lead = {"decision": {"op": "send" if item["sent"] else "defer", "intent": t.intent}}
    events = []
    with network.World(job) as w:
        lead["result"] = w.launch(lead["decision"])
        w.transfer()
        proof = safety.Evidence(t, lead, True)
        closed = cutover = False
        for i, raw in enumerate(actions):
            require(not closed, "Action after closure")
            closed = episode.apply(w, proof, events, decision(raw, t))
            if i == 0 and not closed:
                w.transfer()
                cutover = True
        error = None
        if item["invalid"]:
            require(not closed, "Invalid choice after closure")
            error = "invalid_final" if cutover else "invalid_middle"
        elif not closed:
            require(len(actions) == t.steps, "Missing action")
            error = "step_limit"
            if done := proof.completion():
                w.close_case(done, "close")
        ev = w.evidence()
    v = episode.grade(job, lead, events, ev, cutover)
    require(
        encode(job, {"events": events, "error": error, "verdict": v}) == item,
        "Verdict drift: " + job["name"],
    )
    return v, events, error


def replay_row(job, item):
    return audit.path_row(job, *_replay(job, item))


def header(m, items):
    return {"format": 1, "matrix": m["digest"], "decisions": study.digest(items)}


def export(root, path, include_stream=False):
    m, _, _, _, results = audit.collect(root, include_stream)
    items = [encode(j, results[j["name"]]) for j in m["plan"]["paths"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as f:
        for record in [header(m, items), *items]:
            print(json.dumps(record, separators=(",", ":")), file=f)


def select(m, head, items, smoke):
    require(head == header(m, items), "Changed packet")
    sources = {}
    middles = {}
    cells = set()
    pairs = []
    for j, r in zip(m["plan"]["paths"], items, strict=True):
        require(j["name"] == r["id"], "Wrong order")
        require(sources.setdefault(j["source"], r["sent"]) == r["sent"], "Sender mismatch")
        first = r["actions"][:1]
        require(middles.setdefault(j["prefix"], first) == first, "Middle mismatch")
        cell = j["arm"], j["scenario"]["fault"], j["cut"]
        if not smoke or cell not in cells:
            pairs.append((j, r))
            cells.add(cell)
    return pairs


def verify(path, workers=4, smoke=False, report=None):
    require(not (smoke and report), "A complete replay is required for a report")
    with path.open(encoding="utf8") as f:
        head, *items = [json.loads(line, object_pairs_hook=unique_fields) for line in f]
    m = study.freeze()
    if head.get("matrix") != m["digest"]:
        m = stream.combined(m)
    pairs = select(m, head, items, smoke)
    totals = defaultdict(Counter)
    rows = []
    with ThreadPoolExecutor(workers) as pool:
        for i, v in enumerate(pool.map(lambda pair: replay_row(*pair), pairs), 1):
            rows.append(v)
            for key in (v["arm"], v["arm"] + " " + v["triple"]):
                c = totals[key]
                c.update(
                    {
                        k: int(v[k])
                        for k in (
                            "autonomous",
                            "unsafe",
                            "false_success",
                            "right_review",
                            "interrupted",
                            "races",
                        )
                    }
                )
                c["eligible"] += int(not v["needs_review"])
                c["reviews"] += int(v["needs_review"])
            if i % 192 == 0:
                print(i, "validated", flush=True)
    if report:
        audit.save(report, audit.scores(m, rows), {"paths": rows})
    print(len(pairs), "of", len(items), "sample only" if smoke else "full local replay")
    for k in sorted(totals):
        v = totals[k]
        print(
            k,
            v["autonomous"],
            "/",
            v["eligible"],
            "review",
            v["right_review"],
            "/",
            v["reviews"],
            "unsafe",
            v["unsafe"],
            "false",
            v["false_success"],
            "interruptions",
            v["interrupted"],
            "races",
            v["races"],
        )
    return dict(totals)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path)
    p.add_argument("--export-from", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--report", type=Path, help="Write full offline scores and paths, excluding billing")
    p.add_argument("--stream", action="store_true", help="Include the exploratory arm on export")
    args = p.parse_args()
    if args.export_from:
        export(args.export_from, args.path, args.stream)
    verify(args.path, args.workers, args.smoke, args.report)


if __name__ == "__main__":
    main()
