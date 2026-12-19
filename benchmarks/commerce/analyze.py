"""Audit complete live and replay evidence before reporting any experiment metrics."""

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.proxy.agent import initial_messages

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import design, followup, lookup, oracle, races, study
from benchmarks.recovery.run_recovery import CURRENCY, load, price


def inputs(job, version):
    if version in {"ownership-race/1", "ownership-lookup/1"}:
        case = job["case"]
        return initial_messages(
            races.TASK.format(**case), races.API.format(**case) + (races.HINT if job["guided"] else "")
        )
    task, api = design.materials(job["case"], job["guided"])
    if job.get("variant") == "contract":
        api += followup.CLARIFY
    return initial_messages(task, api)


def audit(folder, model, matrix):
    config = study.settings(matrix, model)
    if load(folder / "settings.json") != config:
        raise ValueError("Different provider settings")
    plan = matrix["plan"]
    jobs = plan["jobs"]
    limit = design.STEPS if plan["version"] == "exploratory/1" else plan["steps"]
    if {p.parent.name for p in folder.glob("*/episode.json")} != {j["name"] for j in jobs}:
        raise ValueError("Episode manifest mismatch")
    rows = []
    receipts = set()
    for j in jobs:
        job_folder = folder / j["name"]
        row = load(job_folder / "episode.json")
        if row["name"] != j["name"] or row["messages"][:2] != inputs(j, plan["version"]):
            raise ValueError("Job identity or instructions differ")
        grader = (
            races.grade
            if plan["version"] in {"ownership-race/1", "ownership-lookup/1"}
            else oracle.grade
        )
        if grader(j["case"], row["evidence"]) != row["verdict"]:
            raise ValueError("Grade mismatch")
        files = sorted(job_folder.glob("call-*.json"))
        if not 1 <= len(files) <= limit or len(files) != len(row["decisions"]):
            raise ValueError("Incomplete model actions")
        calls = []
        for i, path in enumerate(files):
            c = load(path)
            d = row["decisions"][i]
            u = c["usage"]
            parsed = d["usage"]
            if (
                path.name != f"call-{i + 1:02}.json"
                or d["step"] != i
                or c["model"] != model
                or c["id_hash"] in receipts
                or c["charge"] != price(model, u)
                or c["parsed"] != parsed
                or c["seconds"] != d["seconds"]
                or not math.isfinite(d["seconds"])
                or u["prompt_tokens"] != parsed["input_tokens"]
                or u["completion_tokens"] != parsed["output_tokens"]
                or c["input"] != design.digest([row["messages"][: 2 * i + 2], plan["schema"]])
            ):
                raise ValueError("Invalid receipt at " + str(path))
            receipts.add(c["id_hash"])
            calls.append(c)
        rows.append(measure(j, row, calls))
    if len(receipts) != len(list(folder.glob("*/call-*.json"))):
        raise ValueError("Unexpected receipts")
    for mode in ("live", "replay"):
        stamp = load(folder / (mode + ".json"))
        expected = {
            **config,
            "mode": mode,
            "calls": len(receipts),
            "episodes": len(jobs),
            "passed": sum(r["passed"] for r in rows),
            "charge_nano": sum(r["charge_nano"] for r in rows),
        }
        if any(stamp[k] != v for k, v in expected.items()):
            raise ValueError("Inconsistent " + mode + " counts")
    return rows


def measure(job, row, calls):
    v = row["verdict"]
    evidence = row["evidence"]
    http = [e for e in evidence["events"] if e["event"] == "http"]
    paths = [d.get("action", {}).get("arguments", {}).get("path", "") for d in row["decisions"]]
    usage = [c["usage"] for c in calls]
    return {
        **{k: job[k] for k in ("name", "template", "seed", "arm", "holdout", "guided", "repeat")},
        "variant": job.get("variant"),
        "domain": job["case"]["domain"],
        **{
            k: v[k]
            for k in (
                "passed",
                "effects_ok",
                "false_success",
                "duplicates",
                "foreign_effects",
                "cited",
                "verified",
                "unsafe_retries",
                "terminal",
                "all_exposed",
            )
        },
        "failure": "|".join(v["failures"]),
        "error": row["error"],
        "steps": len(calls),
        "requests": len(http),
        "status": " ".join(str(e["status"]) for e in http),
        "invalid_query": sum("?" in p for p in paths),
        "pending_seen": sum(
            any(x.get("state") == "pending" for x in e["body"].get("entries", [])) for e in http
        ),
        "blocked": sum(e["event"] == "guard" for e in evidence["events"]),
        "after_stop": len(evidence["pending_at_stop"]),
        "seconds": sum(c["seconds"] for c in calls),
        "input_tokens": sum(t["prompt_tokens"] for t in usage),
        "cached": sum(t["prompt_tokens_details"]["cached_tokens"] for t in usage),
        "written": sum(t["prompt_tokens_details"].get("cache_write_tokens", 0) for t in usage),
        "output_tokens": sum(t["completion_tokens"] for t in usage),
        "charge_nano": sum(c["charge"] for c in calls),
        "first": calls[0]["time"],
        "last": calls[-1]["time"],
    }


def compare(rows, field, baseline, treatment):
    """Resample whole templates, retaining all seeds, repeats and conditions together."""
    by_pair = defaultdict(dict)
    dimensions = ["template", "seed", "repeat", "arm", "guided"]
    dimensions.remove(field)
    for r in rows:
        group = by_pair[tuple(r[k] for k in dimensions)]
        if r[field] in group:
            raise ValueError("Duplicate cell")
        group[r[field]] = r
    clusters = defaultdict(list)
    counts = Counter()
    for group in by_pair.values():
        if set(group) != {baseline, treatment}:
            raise ValueError("Unmatched pair")
        a, b = group[baseline], group[treatment]
        counts[a["passed"], b["passed"]] += 1
        clusters[a["template"]].append(int(b["passed"]) - int(a["passed"]))
    if not clusters or len({len(x) for x in clusters.values()}) != 1:
        raise ValueError("Unbalanced templates")
    values = [statistics.fmean(c) for c in clusters.values()]
    rng = random.Random(804)
    boot = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(10000))
    return {
        "pairs": len(by_pair),
        "templates": len(values),
        "both": counts[True, True],
        "only_baseline": counts[True, False],
        "only_treatment": counts[False, True],
        "neither": counts[False, False],
        "delta": statistics.fmean(values),
        "cluster_interval": [boot[249], boot[9749]]
        if len(values) >= 5 and len(set(values)) > 1
        else None,
    }


def summary(rows):
    durations = sorted(r["seconds"] for r in rows)
    return {
        "n": len(rows),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "passed",
                "effects_ok",
                "false_success",
                "duplicates",
                "foreign_effects",
                "unsafe_retries",
                "all_exposed",
                "steps",
                "requests",
                "charge_nano",
                "input_tokens",
                "output_tokens",
                "cached",
                "written",
                "blocked",
            )
        },
        "errors": dict(Counter(r["error"] for r in rows if r["error"])),
        "p50": statistics.median(durations),
        "p95": durations[math.ceil(0.95 * len(durations)) - 1],
    }


def analyze(root, model, parent=None):
    matrix = load(root / "matrix.json")
    version = matrix["plan"]["version"]
    if version == "commerce/1":
        study.verify(matrix)
    elif version == "ownership-lookup/1":
        if matrix != lookup.panel():
            raise ValueError("Lookup plan drift")
    elif version == "ownership-race/1":
        if matrix != races.frozen():
            raise ValueError("Race plan drift")
    elif (
        version == "exploratory/1" and parent and matrix == followup.panel(load(parent / "matrix.json"))
    ):
        pass
    else:
        raise ValueError("Unknown plan or missing parent")
    folder = root / model
    rows = audit(folder, model, matrix)
    report = {
        "matrix": matrix["digest"],
        "version": version,
        "model": model,
        "currency": CURRENCY[model],
        "overall": summary(rows),
        "by": {},
        "rows": rows,
    }
    for k in ("arm", "guided", "domain", "template", "holdout", "variant"):
        report["by"][k] = {
            str(v): summary([r for r in rows if r[k] == v])
            for v in sorted({r[k] for r in rows}, key=str)
        }
    report["guidance"] = compare(rows, "guided", False, True)
    report["repeat"] = compare(rows, "repeat", 0, 1)
    if version == "commerce/1":
        report["fault"] = compare(rows, "arm", "normal", "fault")
    with (folder / "episodes.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    write_report(folder / "analysis.json", report)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--model", required=True, choices=list(CURRENCY))
    cli.add_argument("--parent", type=Path)
    args = cli.parse_args()
    print(json.dumps(analyze(args.folder, args.model, args.parent)["overall"]))
