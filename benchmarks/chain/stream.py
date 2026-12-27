"""Exploratory fourth arm. Reuse frozen prefixes and preserve the middle turn as messages.

This module is separately fingerprinted. Never modify an existing primary run or
count the shared source and middle receipts a second time.
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.relay.design import encode
from benchmarks.relay.episode import message

from . import design, network, study

meter = study.meter


def manifest(base):
    paths = [
        {**j, "name": j["name"].removesuffix("-record") + "-stream", "arm": "stream"}
        for j in base["plan"]["paths"]
        if j["arm"] == "record"
    ]
    spec = {
        "type": "exploratory",
        "source": study.digest(Path(__file__).read_text(encoding="utf8")),
        "primary_matrix": base["digest"],
        "paths": paths,
        "contrast": "stream-record",
    }
    return {**spec, "digest": study.digest(spec)}


def combined(base):
    extra = manifest(base)
    plan = base["plan"]
    return {
        **base,
        "digest": extra["digest"],
        "primary_matrix": base["digest"],
        "plan": {
            **plan,
            "arms": [*plan["arms"], "stream"],
            "paths": [*plan["paths"], *extra["paths"]],
            "contrasts": [*plan["contrasts"], extra["contrast"]],
        },
    }


def transform(messages):
    """Only move the already observed event and its time binding to a turn pair."""
    intro, sep, payload = messages[2]["content"].partition(" Delivered handoff record (data): ")
    require(bool(sep), "Missing typed record")
    data = json.loads(payload)
    (event,) = data.pop("read_only_events")
    window = data.pop("authorization_window", None)
    require(event["tick"] == 0 and data["ownership"]["desk_tick"] == 1, "Not a first action")
    # Keep the system text, ownership, budget and observation values. The role
    # of the preceding assistant message is the previous operator.
    feedback = encode(event["observation"]) + ". " + intro
    if window is not None:
        feedback += " authorization_window=" + encode(window)
    return [
        *messages[:2],
        message("user", "Delivered handoff record (data): " + encode(data)),
        message("assistant", encode(event["action"])),
        message("user", feedback),
        *messages[3:],
    ]


class Journal(meter.Journal):
    def next(self, messages, **kwargs):
        return super().next(transform(messages), **kwargs)


def run_one(root, stage, job, journal, peers=None, control=None):
    return study.recover(root, stage, {**job, "arm": "record"}, journal, peers, control)


def jobs(extra, lane, stage):
    require(stage in ("paths", "cuts"), "Final stage required")
    return [j for j in extra["paths"] if j["lane"] == lane and j["cut"] == (stage == "cuts")]


def check_index(root, extra, lane, stage):
    expected = {
        j["name"]: study.digest(study.result(root / "stream", lane, j["name"]))
        for j in jobs(extra, lane, stage)
    }
    require(
        meter.load(root / "stream" / lane / (stage + ".json"))
        == {"digest": extra["digest"], "records": expected},
        "Supplement index drift",
    )


def run(args):
    root = args.root
    base = study.verify(root)
    extra = manifest(base)
    location = root / "stream"
    if args.command == "prepare":
        study.store_once(location / "matrix.json", extra)
        print(extra["digest"])
        return
    require(meter.load(location / "matrix.json") == extra, "Exploratory plan changed")
    require(args.lane and args.stage, "Choose a lane and stage")
    lane = args.lane
    live = args.command == "live"
    peers = control = None
    for k in design.MODELS:
        for stage in study.STAGES:
            study.check_index(root, base, stage, k)
        if args.stage == "cuts":
            check_index(root, extra, k, "paths")
    if live:
        require(args.cap_cents and args.cap_cents > 0 and args.nodes, "Missing budget or guests")
        peers, identity = network.connect(args.nodes)
        study.check_hosts(root, base, identity)
        if args.stage == "cuts":
            require(args.qmp and args.workers == 1, "Exclusive access required")
            control = meter.load(args.qmp)["bank"]
    target = location / lane
    model = design.MODELS[lane]
    selected = jobs(extra, lane, args.stage)
    start = time.monotonic()
    with meter.live_lock(target):
        original = meter.Budget(root / lane, model, 0)
        remaining = (args.cap_cents or 0) * meter.NANO // 100 - original.used
        budget = meter.Budget(target, model, remaining)

        def one(job):
            if budget.stopped:
                return None
            folder = target / job["name"]
            saved = folder / "result.json"
            provider = meter.instance(model) if live and not saved.exists() else None
            log = Journal(budget, folder, provider)
            try:
                data = run_one(root, args.stage, job, log, peers if provider else None, control)
                require(log.index == len(list(folder.glob("call-*.json"))), "Unmatched requests")
                if live:
                    study.store_once(saved, data)
                else:
                    require(data == meter.load(saved), "Stream replay drift")
                return job["name"], study.digest(data)
            except Exception as exc:
                budget.stopped = True
                raise RuntimeError(
                    f"Stopped at {job['name']} ({log.problem or type(exc).__name__})"
                ) from exc
            finally:
                if provider:
                    provider.client.close()

        records = {}
        with ThreadPoolExecutor(args.workers) as pool:
            for pair in pool.map(one, selected):
                if pair is None:
                    continue
                records[pair[0]] = pair[1]
                if len(records) % 24 == 0:
                    print(
                        lane,
                        args.stage,
                        len(records),
                        "/",
                        len(selected),
                        budget.calls,
                        round((original.used + budget.used) / 1e9, 4),
                        "reserved",
                        round(time.monotonic() - start, 1),
                        flush=True,
                    )
        require(len(records) == len(selected), "Incomplete stream")
        idx = {"digest": extra["digest"], "records": records}
        if live:
            study.store_once(target / (args.stage + ".json"), idx)
        else:
            check_index(root, extra, lane, args.stage)
        print(
            lane,
            args.stage,
            len(records),
            "verified",
            original.calls + budget.calls,
            (original.used + budget.used) / 1e9,
            meter.CURRENCY[model],
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "live", "replay"])
    p.add_argument("root", type=Path)
    p.add_argument("--lane", choices=design.MODELS)
    p.add_argument("--stage", choices=("paths", "cuts"))
    p.add_argument("--nodes", type=Path)
    p.add_argument("--qmp", type=Path)
    p.add_argument("--cap-cents", type=int)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    run(p.parse_args())


if __name__ == "__main__":
    main()
