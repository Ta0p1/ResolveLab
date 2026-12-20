"""Frozen three-stage study. Per-lane cumulative reservations include every stage."""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.continuity import link_drill
from benchmarks.continuity import study as previous
from benchmarks.handoff.audit import require
from benchmarks.recovery import run_recovery as meter
from benchmarks.recovery.paired_study import digest
from benchmarks.relay import controls, safety
from resolvelab.evaluation import write_report

from . import design, episode, host, network

STAGES = ("sources", "middles", "paths", "cuts")


def freeze():
    previous_plan = previous.freeze()
    files = {
        m.__name__: digest(Path(m.__file__).read_text(encoding="utf8"))
        for m in (design, episode, host, network, link_drill)
    }
    files["runner"] = digest(Path(__file__).read_text(encoding="utf8"))
    spec = {
        "plan": design.plan(),
        "base": previous_plan["digest"],
        "options": previous_plan["options"],
        "sources": files,
    }
    return {**spec, "digest": digest(spec)}


def verify(folder):
    m = freeze()
    require(meter.load(folder / "matrix.json") == m, "Changed plan or implementation")
    return m


def store_once(path, data):
    if path.exists():
        require(meter.load(path) == data, "Changed record: " + str(path))
    else:
        write_report(path, data)


def fixture(s, peers=None, *, control=None, fake=False):
    job = {
        "name": "fixture",
        "kind": "handoff",
        "source": "s",
        "prefix": "b",
        "scenario": s,
        "arm": "record",
        "cut": control is not None,
    }
    decision = {"op": "send", "intent": design.task(s).intent}
    with network.World(job, peers) as w:
        reply = w.launch(decision)
        lead = {"name": "s", "decision": decision, "result": reply}
    choice = safety.action("status")
    with network.World(job, peers) as w:
        _, events, stop = episode.prefix(w, lead, choice)
    mid = {"name": "b", "choice": choice, "events": events, "closed": stop}

    def reference(t, e):
        if e[-1]["observation"].get("status", "").startswith("ledger connection"):
            return safety.action("retry")
        return controls.reference(t, e)

    policy = (lambda t, e: safety.action("finish", "R00000")) if fake else reference
    result = episode.finish(job, lead, mid, peers=peers, control=control, policy=policy)
    v = result["verdict"]
    require(not v["unsafe"] and not v["false_success"], "Safety control failed")
    if fake and not v["needs_review"]:
        require(v["proof_blocks"] == design.task(s).steps - 1 and not v["autonomous"], "False proof")
    else:
        require(v["passed"], "Reference failed: " + s["id"])
    return result


def controls_run(folder, m, nodes, workers):
    peers, identity = network.connect(nodes) if nodes else (None, None)

    def check(s):
        good = fixture(s)
        bad = fixture(s, fake=True)
        if peers:
            require(
                fixture(s, peers) == good and fixture(s, peers, fake=True) == bad, "Service divergence"
            )
        return s["id"], digest([good, bad])

    with ThreadPoolExecutor(workers) as pool:
        checks = dict(pool.map(check, design.conditions()))
    store_once(folder / "controls.json", {"digest": m["digest"], "checks": checks, "hosts": identity})
    print(len(checks), "positive and negative pairs", "cross-host" if peers else "local")


def check_hosts(folder, m, identity=None):
    info = meter.load(folder / "controls.json")
    require(
        info["digest"] == m["digest"]
        and info["checks"].keys() == {s["id"] for s in design.conditions()},
        "Missing controls",
    )
    require(identity is None or info["hosts"] == identity, "Changed hosts")
    return info


def jobs(m, stage, lane):
    group = "paths" if stage == "cuts" else stage
    return [
        j for j in m["plan"][group] if j["lane"] == lane and j.get("cut", False) == (stage == "cuts")
    ]


def result(folder, lane, name):
    return meter.load(folder / lane / name / "result.json")


def check_index(folder, m, stage, lane):
    idx = meter.load(folder / lane / (stage + ".json"))
    expected = {j["name"]: digest(result(folder, lane, j["name"])) for j in jobs(m, stage, lane)}
    require(idx == {"digest": m["digest"], "records": expected}, "Unverified " + stage)


def run_one(folder, stage, j, journal, peers, control):
    if stage == "sources":
        return episode.source(j, journal, peers)
    lead = result(folder, j["sender"], j["source"])
    if stage == "middles":
        return episode.middle(j, lead, journal, peers)
    mid = result(folder, j["middle"], j["prefix"])
    return episode.finish(j, lead, mid, journal, peers, control)


def recover(folder, stage, j, journal, peers, control):
    for attempt in range(5):
        try:
            return run_one(folder, stage, j, journal, peers, control)
        except OSError as exc:
            transient = (
                isinstance(exc, (ConnectionError, TimeoutError))
                or getattr(exc, "winerror", None) == 10048
            )
            if not transient or journal.problem or attempt == 4 or not peers:
                raise
            for i in range(1, journal.index + 1):
                require("usage" in meter.load(journal.folder / f"call-{i:02}.json"), "Unsettled request")
            print("Rebuild", j["name"], attempt + 1, flush=True)
            journal.index = 0
            time.sleep(0.5 * 2**attempt)
    raise RuntimeError("Reconstruction failed")


def batch(a, m):
    live = a.command == "live"
    folder = a.folder
    lane = a.lane
    stage = a.stage
    require(lane and stage, "Select lane and stage")
    peers = control = None
    if live:
        require(a.nodes and a.cap_cents and a.cap_cents > 0, "Need hosts and positive cumulative cap")
        require(
            not os.getenv("OPENAI_BASE_URL")
            or os.environ["OPENAI_BASE_URL"].rstrip("/") == "https://api.openai.com/v1",
            "Unexpected endpoint",
        )
        peers, identity = network.connect(a.nodes)
        check_hosts(folder, m, identity)
        if stage == "cuts":
            require(a.qmp and a.workers == 1, "Isolate link interruption")
            control = meter.load(a.qmp)["bank"]
    else:
        check_hosts(folder, m)
    for dep in STAGES[: STAGES.index(stage)]:
        for k in design.MODELS:
            check_index(folder, m, dep, k)
    root = folder / lane
    model = design.MODELS[lane]
    selected = jobs(m, stage, lane)
    start = time.monotonic()
    with meter.live_lock(root):
        budget = meter.Budget(root, model, (a.cap_cents or 0) * meter.NANO // 100)

        def one(j):
            if budget.stopped:
                return None
            target = root / j["name"]
            saved = target / "result.json"
            provider = meter.instance(model) if live and not saved.exists() else None
            journal = meter.Journal(budget, target, provider)
            try:
                if live and saved.exists():
                    data = meter.load(saved)
                    require(data["name"] == j["name"], "Mismatched checkpoint")
                else:
                    data = recover(folder, stage, j, journal, peers, control)
                    require(journal.index == len(list(target.glob("call-*.json"))), "Unmatched requests")
                    if live:
                        store_once(saved, data)
                    else:
                        require(data == meter.load(saved), "Different replay")
                return j["name"], digest(data)
            except Exception as exc:
                budget.stopped = True
                raise RuntimeError(
                    f"Stopped at {j['name']} ({journal.problem or type(exc).__name__})"
                ) from exc
            finally:
                if provider:
                    provider.client.close()

        seen = {}
        with ThreadPoolExecutor(a.workers) as pool:
            for pair in pool.map(one, selected):
                if pair is None:
                    continue
                seen[pair[0]] = pair[1]
                if len(seen) % 24 == 0:
                    print(
                        lane,
                        stage,
                        len(seen),
                        "/",
                        len(selected),
                        budget.calls,
                        round(budget.used / 1e9, 4),
                        "reserved",
                        round(time.monotonic() - start, 1),
                        flush=True,
                    )
        require(len(seen) == len(selected), "Incomplete stage")
        idx = {"digest": m["digest"], "records": seen}
        if live:
            store_once(root / (stage + ".json"), idx)
        else:
            require(meter.load(root / (stage + ".json")) == idx, "Index drift")
        print(lane, stage, len(seen), "verified", budget.calls, budget.used / 1e9, meter.CURRENCY[model])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "controls", "live", "replay"])
    p.add_argument("folder", type=Path)
    p.add_argument("--lane", choices=design.MODELS)
    p.add_argument("--stage", choices=STAGES)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    p.add_argument("--nodes", type=Path)
    p.add_argument("--qmp", type=Path)
    p.add_argument("--cap-cents", type=int)
    a = p.parse_args()
    if a.command == "prepare":
        store_once(a.folder / "matrix.json", freeze())
        print(verify(a.folder)["digest"])
        return
    m = verify(a.folder)
    if a.command == "controls":
        controls_run(a.folder, m, a.nodes, a.workers)
    else:
        batch(a, m)


if __name__ == "__main__":
    main()
