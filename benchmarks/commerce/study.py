"""Prepare a complete matrix, validate controls and run metered inference or offline replay."""

import argparse
import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path

from resolvelab import commerce
from resolvelab.evaluation import write_report
from resolvelab.pilot import MODEL, OPTIONS, OUTPUT

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import design, episode, oracle
from benchmarks.recovery.run_recovery import (
    CURRENCY,
    NANO,
    Budget,
    Journal,
    instance,
    live_lock,
    load,
)


def freeze(definition):
    files = {}
    for module in (design, episode, oracle, commerce):
        files[module.__name__] = hashlib.sha256(
            Path(module.__file__).read_text(encoding="utf8").encode()
        ).hexdigest()
    return {"plan": definition, "sources": files, "digest": design.digest([definition, files])}


def verify(matrix):
    plan = matrix["plan"]
    generated = design.plan(plan["templates"][len(design.PUBLIC) :])
    if matrix != freeze(generated):
        raise ValueError("Manifest, code or task drift")


def controls(matrix, workers):
    def check(job):
        good = episode.run(job, policy=episode.reference)
        bad = episode.run(job, policy=lambda c, t: c.finish("resolved", "done"))
        if not good["verdict"]["passed"] or not bad["verdict"]["false_success"]:
            raise ValueError(f"Invalid controls for {job['name']}")
        return job["name"]

    cases = [j for j in matrix["plan"]["jobs"] if not j["guided"] and not j["repeat"]]
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(check, cases))


def settings(matrix, model):
    options = (
        OPTIONS if model == MODEL else {"thinking": "disabled", "temperature": 0, "max_output": OUTPUT}
    )
    return {"matrix": matrix["digest"], "model": model, "currency": CURRENCY[model], "options": options}


def execute(matrix, folder, model, workers, cap_cents, run_episode=episode.run):
    live = cap_cents is not None
    if live and (cap_cents <= 0 or type(cap_cents) is not int):
        raise ValueError("Live inference requires a positive cap in cents or fen")
    configuration = settings(matrix, model)
    config_path = folder / "settings.json"
    if live and not config_path.exists():
        if any(p.name != ".live" for p in folder.iterdir()):
            raise ValueError("A new run needs an empty output directory")
        write_report(config_path, configuration)
    if load(config_path) != configuration:
        raise ValueError("Run configuration changed")
    budget = Budget(folder, model, (cap_cents or 0) * NANO // 100)
    jobs = matrix["plan"]["jobs"]
    start = time.monotonic()

    def one(job):
        path = folder / job["name"]
        result = path / "episode.json"
        if budget.stopped:
            return
        provider = instance(model) if live and not result.exists() else None
        try:
            journal = Journal(budget, path, provider)
            row = run_episode(job, journal)
            if row["error"] == "inference_error":
                raise RuntimeError(
                    f"{job['name']} stopped ({journal.problem or 'budget or replay guard'})"
                )
            if not row["decisions"] or len(row["decisions"]) != len(list(path.glob("call-*.json"))):
                raise ValueError("Incomplete call evidence")
            if result.exists():
                if load(result) != row:
                    raise ValueError("Episode replay differs: " + job["name"])
            elif live:
                write_report(result, row)
            else:
                raise ValueError("Missing episode")
            return row["verdict"]["passed"]
        except BaseException:
            budget.stopped = True
            raise
        finally:
            if provider:
                provider.client.close()

    with ThreadPoolExecutor(workers) as pool:
        results = []
        for index, value in enumerate(pool.map(one, jobs), 1):
            results.append(value)
            if index % 20 == 0:
                print(
                    index,
                    "episodes",
                    budget.calls,
                    "receipts",
                    round(time.monotonic() - start, 1),
                    "s",
                    flush=True,
                )
    actual = {p.parent.name for p in folder.glob("*/episode.json")}
    if budget.stopped or actual != {j["name"] for j in jobs} or None in results:
        raise ValueError("Incomplete run")
    record = {
        **configuration,
        "episodes": len(results),
        "passed": sum(results),
        "calls": budget.calls,
        "charge_nano": budget.used,
        "mode": "live" if live else "replay",
        "workers": workers,
        "cap_cents": cap_cents,
    }
    write_report(folder / (record["mode"] + ".json"), record)
    print(len(results), sum(results), budget.calls, budget.used / NANO, CURRENCY[model])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("prepare", "controls", "live", "replay"))
    p.add_argument("folder", type=Path)
    p.add_argument("--private", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--model", choices=list(CURRENCY))
    p.add_argument("--cap-cents", type=int)
    args = p.parse_args()
    folder = args.folder
    source = folder / "matrix.json"
    if args.mode == "prepare":
        if source.exists():
            p.error("Matrix already exists")
        matrix = freeze(design.plan(design.read_private(args.private)))
        write_report(source, matrix)
        print(matrix["digest"], len(matrix["plan"]["jobs"]))
        return
    if args.private:
        p.error("--private can only be used to prepare the matrix")
    matrix = load(source)
    verify(matrix)
    if args.mode == "controls":
        ids = controls(matrix, args.workers)
        write_report(folder / "control-check.json", {"digest": matrix["digest"], "cases": ids})
        print(len(ids), "positive and negative controls passed")
        return
    if not args.model:
        p.error("Select --model")
    live = args.mode == "live"
    if live and not args.cap_cents:
        p.error("An explicit --cap-cents is required")
    if live:
        expected = [j["name"] for j in matrix["plan"]["jobs"] if not j["guided"] and not j["repeat"]]
        if load(folder / "control-check.json") != {"digest": matrix["digest"], "cases": expected}:
            raise ValueError("Controls did not pass for this matrix")
    output = folder / args.model
    with live_lock(output) if live else nullcontext():
        execute(matrix, output, args.model, args.workers, args.cap_cents if live else None)


if __name__ == "__main__":
    main()
