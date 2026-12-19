"""Full parity: CaseDesk behind the fault proxy reproduces grader v2's published verdicts.

For every published v0.4 test episode (including actor faults; see
``resolvelab.proxy.casedesk``), the recorded actions are replayed through the proxy in front of
an unchanged CaseDesk service whose HTTP faults are off. The proxy injects the faults and its
declarative rules grade the log. Each verdict (pass, and failure category) is compared with
the one grader v2 published. GPU-free, over real HTTP.

    python scripts/check_proxy_parity.py                 # every in-scope episode of every arm
    python scripts/check_proxy_parity.py --sample        # deterministic CI sample
    python scripts/check_proxy_parity.py --output parity.json

Exits 1 on disagreement and 2 on invalid selection or incomplete coverage.
"""

import argparse
import json
import sys
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from pathlib import Path

from resolvelab.casedesk.manifest import load_manifest
from resolvelab.proxy.casedesk import in_scope, replay_actions

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "artifacts" / "v0.4"


def stratified(arms=None):
    """Greedy, deterministic cover over published identities and prior outcomes only."""
    candidates = {}
    for path in sorted((BUNDLE / "test").glob("*.json")):
        if arms and path.stem not in arms:
            continue
        for row in json.loads(path.read_text(encoding="utf-8"))["rows"]:
            candidates[path.stem, row["spec_id"]] = {
                ("arm", path.stem),
                ("outcome", row["composition"], row["passed"]),
                ("category", row["failure_category"]),
            }
    needed = set().union(*candidates.values())
    selected = set()
    while needed:
        choice = max(candidates, key=lambda key: len(candidates[key] & needed))
        needed -= candidates[choice]
        selected.add(choice)
    return selected


def published_episodes(every=1, arms=None, keys=None):
    """(arm, spec_id, recorded actions, published verdict) for the in-scope test episodes."""
    manifest = load_manifest(ROOT / "benchmarks" / "casedesk-v2.json")
    specs = {spec["id"]: spec for spec in manifest["episodes"]["test"]}
    index = 0
    for report_path in sorted((BUNDLE / "test").glob("*.json")):
        arm = report_path.stem
        if arms and arm not in arms:
            continue
        report = json.loads(report_path.read_text(encoding="utf-8"))
        name = report["arm"]["name"]
        seed = report["arm"].get("seed")
        identity = name if seed is None else f"{name}-{seed}"
        if identity != arm or [r["spec_id"] for r in report["rows"]] != list(specs):
            raise ValueError(f"Unexpected identity or episode coverage for {arm}")
        with zipfile.ZipFile(BUNDLE / "traces" / "test" / f"{arm}.zip") as traces:
            for row in report["rows"]:
                spec = specs[row["spec_id"]]
                if not in_scope(spec):
                    raise ValueError("Missing proxy mapping for published case")
                if keys is not None and (arm, spec["id"]) not in keys:
                    continue
                index += 1
                if (index - 1) % every:
                    continue
                trace = json.loads(traces.read(row["trace"]))
                if trace["spec"] != spec:
                    raise ValueError(f"Trace and manifest disagree for {arm} / {spec['id']}")
                actions = [d["action"] for d in trace["decisions"] if "action" in d]
                yield arm, spec, actions, trace["verdict"]


def _replay(episode):
    arm, spec, actions, published = episode
    verdict = replay_actions(spec, actions).verdict()
    return {
        "arm": arm,
        "spec_id": spec["id"],
        "composition": spec["composition"],
        "published": {"passed": published["passed"], "category": published["failure_category"]},
        "proxy": {"passed": verdict["passed"], "category": verdict["failure_category"]},
        "agree": verdict["passed"] == published["passed"]
        and verdict["failure_category"] == published["failure_category"],
        "failed_checks": [c["rule"] for c in verdict["checks"] if c["passed"] is False],
    }


def check(every=1, arms=None, progress=False, keys=None, workers=1):
    """Read the published bundle once and preserve its order across isolated workers."""
    rows = []
    entries = published_episodes(every, arms, keys)
    with ProcessPoolExecutor(workers) if workers > 1 else nullcontext() as pool:
        execute = pool.map if pool else map
        for row in execute(_replay, entries):
            rows.append(row)
            if progress and len(rows) % 50 == 0:
                print(f"  {len(rows)} episodes replayed", file=sys.stderr, flush=True)
    return rows


def table(rows, key):
    total, agree = Counter(), Counter()
    for row in rows:
        total[row[key]] += 1
        agree[row[key]] += row["agree"]
    return {name: [agree[name], total[name]] for name in sorted(total)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sample = parser.add_mutually_exclusive_group()
    sample.add_argument(
        "--sample", action="store_true", help="Cover each arm, failure and composition outcome"
    )
    sample.add_argument("--every", type=int, default=1, help="replay every Nth in-scope episode")
    parser.add_argument("--arm", action="append", help="only these arms (report names)")
    parser.add_argument("--workers", type=int, choices=range(1, 17), default=1)
    parser.add_argument("--output", type=Path, help="write every row and the tables as JSON")
    args = parser.parse_args()
    available = {p.stem for p in (BUNDLE / "test").glob("*.json")}
    analysis = json.loads((BUNDLE / "analysis-test.json").read_text(encoding="utf-8"))
    published_arms = {
        name if seed == "None" else f"{name}-{seed}"
        for name, arm in analysis["arms"].items()
        for seed in arm["seeds"]
    }
    selected = set(args.arm or published_arms)
    if args.every < 1 or not selected or selected - available:
        parser.error("Use a positive --every and published --arm names")
    if (
        len(published_arms) != 16
        or selected - published_arms
        or (not args.arm and available != published_arms)
    ):
        parser.error("Expected the 16 published v0.4 test arms")
    try:
        ids = [
            s["id"] for s in load_manifest(ROOT / "benchmarks" / "casedesk-v2.json")["episodes"]["test"]
        ]
        if len(set(ids)) != 120:
            raise ValueError("Expected 120 unique published cases")
        keys = (
            stratified(selected)
            if args.sample
            else set([(a, i) for a in sorted(selected) for i in ids][:: args.every])
        )
        rows = check(1, selected, progress=True, keys=keys, workers=args.workers)
    except (KeyError, ValueError, OSError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    if len(rows) != len(keys) or {(r["arm"], r["spec_id"]) for r in rows} != keys:
        parser.error("Unexpected number of in-scope episodes")
    by_arm, by_composition = table(rows, "arm"), table(rows, "composition")
    published = Counter(r["published"]["passed"] for r in rows)
    print(f"{'arm':<20} agree / episodes")
    for name, (agree, total) in by_arm.items():
        print(f"{name:<20} {agree:>5} / {total}")
    print(f"\n{'composition':<26} agree / episodes")
    for name, (agree, total) in by_composition.items():
        print(f"{name:<26} {agree:>5} / {total}")
    disagreements = [r for r in rows if not r["agree"]]
    print(
        f"\n{sum(r['agree'] for r in rows)} / {len(rows)} verdicts agree "
        f"({published[True]} published passes, {published[False]} failures)"
    )
    for row in disagreements:
        print(
            f"  {row['arm']} {row['spec_id']}: published {row['published']}, "
            f"proxy {row['proxy']}, failed checks {row['failed_checks']}"
        )
    if args.output:
        summary = {
            "arms": by_arm,
            "compositions": by_composition,
            "rows": rows,
            "disagreements": disagreements,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    return 1 if disagreements else 0


if __name__ == "__main__":
    sys.exit(main())
