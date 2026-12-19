"""Run paired, budgeted live relay paths. Replay never creates a provider."""

import argparse
import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.pilot import OPTIONS, OUTPUT
from resolvelab.providers import openai_compat

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.handoff import cluster, worker
from benchmarks.handoff import episode as pilot
from benchmarks.recovery import run_recovery as meter
from benchmarks.recovery.paired_study import digest
from benchmarks.relay import bank, controls, design, episode, oracle, safety, services


def freeze():
    modules = (
        cluster,
        worker,
        pilot,
        openai_compat,
        meter,
        bank,
        controls,
        design,
        episode,
        oracle,
        safety,
        services,
    )
    sources = {m.__name__: Path(m.__file__) for m in modules}
    sources["runner"] = Path(__file__)
    manifest = {
        "plan": design.matrix(),
        "sources": {
            name: hashlib.sha256(path.read_text(encoding="utf8").encode()).hexdigest()
            for name, path in sources.items()
        },
        "options": {
            "sol": OPTIONS,
            "flash": {"thinking": "disabled", "temperature": 0, "max_output": OUTPUT},
        },
    }
    return {**manifest, "digest": digest(manifest)}


def verify(folder):
    manifest = meter.load(folder / "matrix.json")
    if manifest != freeze():
        raise ValueError("Source, tariff, configuration or matrix drift")
    return manifest


def verify_controls(folder, manifest):
    if meter.load(folder / "controls.json") != {
        "digest": manifest["digest"],
        "controls": controls.expected(),
    }:
        raise ValueError("Control gate failed")


def validate_paths(folder, manifest):
    for lane in design.MODELS:
        summary = meter.load(folder / lane / "sources.json")
        expected = [j for j in manifest["plan"]["sources"] if j["sender"] == lane]
        if summary["digest"] != manifest["digest"] or summary["rows"] != {
            j["name"]: digest(meter.load(folder / lane / j["name"] / "result.json")) for j in expected
        }:
            raise ValueError("Sender checkpoint changed")


def run_batch(
    folder, manifest, lane, stage, workers, cap=None, *, runner=episode, check_controls=verify_controls
):
    live = cap is not None
    root = folder / lane
    model = design.MODELS[lane]
    check_controls(folder, manifest)
    if stage == "paths":
        validate_paths(folder, manifest)
    if live and cap <= 0:
        raise ValueError("A positive cumulative cap is required")
    settings = {"digest": manifest["digest"], "model": model}
    config = root / "settings.json"
    if live and not config.exists():
        if any(p.name != ".live" for p in root.iterdir()):
            raise ValueError("Unbound model folder")
        write_report(config, settings)
    if meter.load(config) != settings:
        raise ValueError("Unexpected model folder")
    budget = meter.Budget(root, model, (cap or 0) * meter.NANO // 100)
    side = "sender" if stage == "sources" else "receiver"
    jobs = [j for j in manifest["plan"][stage] if j[side] == lane]
    start = time.monotonic()

    def one(job):
        if budget.stopped:
            return None
        target = root / job["name"]
        saved = target / "result.json"
        provider = meter.instance(model) if live and not saved.exists() else None
        journal = meter.Journal(budget, target, provider)
        try:
            if stage == "sources":
                row = runner.sender(job, journal)
                count = 2
            else:
                lead = meter.load(folder / job["sender"] / job["source"] / "result.json")
                row = runner.receiver(job, lead, journal)
                count = len(row["events"]) + int(row["error"] == "invalid_choice")
            calls = sorted(target.glob("call-*.json"))
            if not count or count != journal.index or len(calls) != count:
                raise ValueError("Missing or excess decision")
            if saved.exists():
                if row != meter.load(saved):
                    raise ValueError("Replayed state diverged")
            elif live:
                write_report(saved, row)
            else:
                raise ValueError("Missing result")
            return job["name"], digest(row)
        except Exception as exc:
            budget.stopped = True
            raise RuntimeError(
                f"Stopped at {job['name']} ({journal.problem or type(exc).__name__})"
            ) from exc
        finally:
            if provider:
                provider.client.close()

    results = {}
    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(one, jobs):
            if result is None:
                continue
            results[result[0]] = result[1]
            if len(results) % 32 == 0:
                print(
                    lane,
                    stage,
                    len(results),
                    "of",
                    len(jobs),
                    budget.calls,
                    "calls",
                    round(budget.used / meter.NANO, 4),
                    "including reserves",
                    round(time.monotonic() - start, 1),
                    "s",
                    flush=True,
                )
    if budget.stopped or len(results) != len(jobs):
        raise ValueError("Run incomplete")
    report = {**settings, "rows": results}
    output = root / (stage + ".json")
    if live:
        write_report(output, report)
        write_report(
            root / (stage + "-meter.json"),
            {
                "calls": budget.calls,
                "cumulative_nano": budget.used,
                "currency": meter.CURRENCY[model],
                "cap": cap,
            },
        )
    elif report != meter.load(output):
        raise ValueError("Replay digest changed")
    print(
        lane,
        stage,
        "verified",
        len(results),
        "cumulative",
        budget.calls,
        budget.used / meter.NANO,
        meter.CURRENCY[model],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "controls", "live", "replay"))
    p.add_argument("folder", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--lane", choices=design.MODELS)
    p.add_argument("--stage", choices=("sources", "paths"))
    p.add_argument("--cap-cents", type=int)
    args = p.parse_args()
    folder = args.folder
    if args.command == "prepare":
        folder.mkdir(parents=True, exist_ok=False)
        m = freeze()
        write_report(folder / "matrix.json", m)
        print(m["digest"], len(m["plan"]["sources"]), len(m["plan"]["paths"]))
        return
    manifest = verify(folder)
    if args.command == "controls":
        rows = controls.run(args.workers)
        write_report(folder / "controls.json", {"digest": manifest["digest"], "controls": rows})
        print(len(rows), "scenarios x four controls passed")
        return
    if not args.lane or not args.stage:
        p.error("Select a stage and a lane")
    live = args.command == "live"
    if live != (args.cap_cents is not None):
        p.error("Use --cap-cents only for live requests")
    with meter.live_lock(folder / args.lane):
        run_batch(folder, manifest, args.lane, args.stage, args.workers, args.cap_cents)


if __name__ == "__main__":
    main()
