"""Freeze the study, test both backends, and meter each independent provider lane."""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.chain import network, stream
from benchmarks.chain import study as chain
from benchmarks.chain.study import check_index, digest, jobs, meter, result, store_once
from benchmarks.handoff.audit import require
from benchmarks.relay import controls, safety

from . import design, episode

STAGES = ("sources", "middles", "paths")


def freeze():
    files = {
        p.stem: digest(p.read_text(encoding="utf8"))
        for p in (Path(m.__file__) for m in (design, episode, stream))
    }
    files["study"] = digest(Path(__file__).read_text(encoding="utf8"))
    base = chain.freeze()
    data = {"base": base["digest"], "plan": design.plan(), "options": base["options"], "sources": files}
    return {**data, "digest": digest(data)}


def verify(folder):
    m = freeze()
    require(meter.load(folder / "matrix.json") == m, "Changed study or model contract")
    return m


def fixture(s, peers=None, *, fake=False):
    j = dict(name="fixture", scenario=s, arm="dialogue", source="a", prefix="b", kind="handoff")
    lead = episode.submission(
        {**j, "name": "a", "check": "approved"}, dict(op="send", intent=design.task(s).intent), peers
    )
    choice = safety.action("status")
    with episode.World(j, peers) as w:
        _, ev, closed = episode.prefix(w, lead, choice)
    mid = dict(name="b", events=ev, choice=choice, closed=closed)

    def policy(task, events):
        if s["fault"] == "revoked":
            return safety.action("retry" if fake else "review")
        if fake:
            return safety.action("finish", "R00000")
        return controls.reference(task, events)

    r = episode.finish(j, lead, mid, None, peers, policy)
    v = r["verdict"]
    require(not v["unsafe"] and not v["false_success"], "Guard failure")
    if fake and not s["fault"].startswith("dark"):
        require(
            v["proof_blocks"] + v["auth_blocks"] == design.task(s).steps - 1 and not v["passed"],
            "Escaped control",
        )
    else:
        require(v["passed"], "Reference failed " + s["id"])
    return r


def controls_run(folder, m, nodes, workers):
    peers, hosts = network.connect(nodes) if nodes else (None, None)

    def check(s):
        pair = [fixture(s, fake=x) for x in (False, True)]
        if peers:
            require(pair == [fixture(s, peers, fake=x) for x in (False, True)], "Host mismatch")
        return s["id"], digest(pair)

    with ThreadPoolExecutor(workers) as pool:
        records = dict(pool.map(check, design.conditions()))
    store_once(folder / "controls.json", dict(digest=m["digest"], checks=records, hosts=hosts))
    print(len(records), "matched control pairs", "cross-host" if peers else "local")


def run_one(folder, stage, j, journal, peers):
    if stage == "sources":
        return episode.source(j, journal, peers)
    lead = result(folder, j["sender"], j["source"])
    if stage == "middles":
        return episode.middle(j, lead, journal, peers)
    return episode.finish(j, lead, result(folder, j["middle"], j["prefix"]), journal, peers)


def recover(folder, stage, j, journal, peers):
    for i in range(5):
        try:
            return run_one(folder, stage, j, journal, peers)
        except OSError as exc:
            transient = (
                isinstance(exc, (ConnectionError, TimeoutError))
                or getattr(exc, "winerror", None) == 10048
            )
            if not transient or journal.problem or i == 4:
                raise
            for k in range(1, journal.index + 1):
                require("usage" in meter.load(journal.folder / f"call-{k:02}.json"), "Unsettled request")
            print("Rebuild", j["name"], i + 1, flush=True)
            journal.index = 0
            time.sleep(0.5 * 2**i)
    raise RuntimeError("Recovery failed")


def batch(a, m):
    live = a.command == "live"
    require(a.lane and a.stage, "Missing lane or stage")
    lane, stage, folder = a.lane, a.stage, a.folder
    ctrl = meter.load(folder / "controls.json")
    require(
        ctrl["digest"] == m["digest"] and set(ctrl["checks"]) == {s["id"] for s in design.conditions()},
        "Missing controls",
    )
    peers = None
    if live:
        require(a.nodes and a.cap_cents and a.cap_cents > 0, "Missing hosts or cap")
        require(
            not os.getenv("OPENAI_BASE_URL")
            or os.environ["OPENAI_BASE_URL"].rstrip("/") == "https://api.openai.com/v1",
            "Unexpected endpoint",
        )
        peers, ident = network.connect(a.nodes)
        require(ctrl["hosts"] == ident, "Changed service host")
    for k in STAGES[: STAGES.index(stage)]:
        for provider in design.MODELS:
            check_index(folder, m, k, provider)
    selected = jobs(m, stage, lane)
    root = folder / lane
    model = design.MODELS[lane]
    with meter.live_lock(root):
        budget = meter.Budget(root, model, (a.cap_cents or 0) * meter.NANO // 100)

        def one(j):
            if budget.stopped:
                return None
            target = root / j["name"]
            path = target / "result.json"
            provider = meter.instance(model) if live and not path.exists() else None
            journal = meter.Journal(budget, target, provider)
            try:
                if live and path.exists():
                    data = meter.load(path)
                    require(data["name"] == j["name"], "Checkpoint mismatch")
                else:
                    data = recover(folder, stage, j, journal, peers)
                    require(journal.index == len(list(target.glob("call-*.json"))), "Unmatched request")
                    if live:
                        store_once(path, data)
                    else:
                        require(data == meter.load(path), "Replay drift")
                return j["name"], digest(data)
            except Exception as exc:
                budget.stopped = True
                raise RuntimeError(
                    f"Stopped at {j['name']} ({journal.problem or type(exc).__name__})"
                ) from exc
            finally:
                if provider:
                    provider.client.close()

        records = {}
        with ThreadPoolExecutor(a.workers) as pool:
            for pair in pool.map(one, selected):
                if pair:
                    records[pair[0]] = pair[1]
                    if len(records) % 32 == 0:
                        print(
                            lane,
                            stage,
                            len(records),
                            "/",
                            len(selected),
                            budget.calls,
                            round(budget.used / 1e9, 4),
                            "reserved",
                            flush=True,
                        )
        require(len(records) == len(selected), "Incomplete stage")
        index = {"digest": m["digest"], "records": records}
        if live:
            store_once(root / (stage + ".json"), index)
        else:
            require(meter.load(root / (stage + ".json")) == index, "Index drift")
        print(
            lane, stage, len(records), "verified", budget.calls, budget.used / 1e9, meter.CURRENCY[model]
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "controls", "live", "replay"])
    p.add_argument("folder", type=Path)
    p.add_argument("--nodes", type=Path)
    p.add_argument("--lane", choices=design.MODELS)
    p.add_argument("--stage", choices=STAGES)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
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
