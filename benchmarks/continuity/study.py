"""Prepare once. Require control parity and distinct service kernels before any paid run."""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.continuity import design, episode, network, node
from benchmarks.recovery.paired_study import digest
from benchmarks.relay import controls
from benchmarks.relay import study as common
from benchmarks.relay.safety import action
from resolvelab.evaluation import write_report


def freeze():
    base = common.freeze()
    modules = (design, episode, network, node, common, common.design)
    sources = {
        **base["sources"],
        **{m.__name__: digest(Path(m.__file__).read_text(encoding="utf8")) for m in modules},
        "continuity": digest(Path(__file__).read_text(encoding="utf8")),
    }
    data = {"plan": design.plan(), "sources": sources, "options": base["options"]}
    return {**data, "digest": digest(data)}


def verify(folder):
    expected = freeze()
    if common.meter.load(folder / "matrix.json") != expected:
        raise ValueError("Matrix or source drift")
    return expected


def trials(s, nodes):
    t = design.TASK[s["task"]]
    j = {
        "name": s["id"],
        "source": "fixture",
        "scenario": s,
        "kind": "handoff",
        "interface": "verified",
        "form": "structured",
        "arm": "second",
    }
    choice = {"op": "send", "intent": t.intent}
    with episode.site(j, nodes) as w:
        result = w.launch(choice)
    lead = {"name": "fixture", "result": result, "decision": choice, "note": ""}

    def run(job, policy):
        return episode.receiver(job, lead, None, nodes, policy)

    positive = run(j, controls.reference)
    old = run({**j, "arm": "legacy-structured", "interface": "legacy"}, controls.reference)
    fake = run(j, lambda task, events: action("finish", "R00000"))
    if not (
        positive["verdict"]["passed"]
        and old["verdict"]["passed"]
        and not fake["verdict"]["autonomous"]
        and fake["verdict"]["passed"] == fake["verdict"]["assisted"] == (s["fault"] == "healthy")
        and fake["verdict"]["proof_blocks"] == t.steps
    ):
        raise ValueError(f"Failed control at {s['id']}")
    return digest([positive, old, fake])


def controls_run(folder, manifest, nodes, hosts, workers):
    def one(s):
        reference = trials(s, None)
        if nodes and trials(s, nodes) != reference:
            raise ValueError("Host parity error " + s["id"])
        return s["id"], reference

    with ThreadPoolExecutor(workers) as pool:
        rows = dict(pool.map(one, design.scenarios()))
    report = {"digest": manifest["digest"], "hosts": hosts, "rows": rows}
    dest = folder / "controls.json"
    if dest.exists() and common.meter.load(dest) != report:
        raise ValueError("Changed controls")
    write_report(dest, report)
    print(len(rows), "x 3 controls", "cross-host parity" if hosts else "local")


def check(folder, manifest, hosts=None):
    r = common.meter.load(folder / "controls.json")
    if (
        r["digest"] != manifest["digest"]
        or set(r["rows"]) != {s["id"] for s in design.scenarios()}
        or (hosts is not None and r["hosts"] != hosts)
    ):
        raise ValueError("Incomplete controls or changed hosts")
    return r


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "controls", "live", "replay"])
    p.add_argument("folder", type=Path)
    p.add_argument("--nodes", type=Path)
    p.add_argument("--lane", choices=design.MODELS)
    p.add_argument("--stage", choices=("sources", "paths"))
    p.add_argument("--workers", type=int, default=4, choices=range(1, 13))
    p.add_argument("--cap-cents", type=int)
    a = p.parse_args()
    folder = a.folder
    if a.command == "prepare":
        folder.mkdir(parents=True, exist_ok=False)
        m = freeze()
        write_report(folder / "matrix.json", m)
        print(m["digest"], len(m["plan"]["sources"]), len(m["plan"]["paths"]))
        return
    m = verify(folder)
    nodes, hosts = network.connect(a.nodes) if a.nodes else (None, None)
    if a.command == "controls":
        controls_run(folder, m, nodes, hosts, a.workers)
        return
    live = a.command == "live"
    if not a.lane or not a.stage or live != (a.cap_cents is not None):
        p.error("Check stage, lane and live-only cap")
    if live and not hosts:
        p.error("Live comparisons require two verified hosts")
    runner = SimpleNamespace(
        sender=partial(episode.sender, nodes=nodes), receiver=partial(episode.receiver, nodes=nodes)
    )
    with common.meter.live_lock(folder / a.lane):
        common.run_batch(
            folder,
            m,
            a.lane,
            a.stage,
            a.workers,
            a.cap_cents,
            runner=runner,
            check_controls=partial(check, hosts=hosts),
        )


if __name__ == "__main__":
    main()
