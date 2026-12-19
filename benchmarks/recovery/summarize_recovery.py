"""Offline paired comparisons. Retain failures and use task IDs as the sampling unit."""

import argparse
import csv
import math
import random
import statistics
import sys
from collections import Counter
from pathlib import Path

from resolvelab.evaluation import write_report
from resolvelab.proxy import grade

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.recovery.paired_study import digest, plan
from benchmarks.recovery.run_recovery import CURRENCY, NANO, load, price


def bootstrap(values, samples=10000):
    rng = random.Random(707)
    stats = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(samples))
    return [
        round(x, 4) for x in (statistics.fmean(values), stats[samples // 40], stats[-1 - samples // 40])
    ]


def paired(rows):
    by_id = {(r["id"], r["arm"]): r for r in rows}
    ids = sorted({r["id"] for r in rows})
    if len(by_id) != len(rows) or len(rows) != 2 * len(ids) or not ids:
        raise ValueError("Require one control and one fault episode per task")
    pairs = [(by_id[i, "control"], by_id[i, "fault"]) for i in ids]
    table = Counter((a["passed"], b["passed"]) for a, b in pairs)
    deltas = [int(b["passed"]) - int(a["passed"]) for a, b in pairs]
    return {
        "n": len(ids),
        "both": table[True, True],
        "control_only": table[True, False],
        "fault_only": table[False, True],
        "neither": table[False, False],
        "delta_pass": statistics.fmean(deltas),
        "delta_steps": bootstrap([b["steps"] - a["steps"] for a, b in pairs]),
        "delta_requests": bootstrap([b["requests"] - a["requests"] for a, b in pairs]),
    }


def summarize(row, job, calls):
    events = row["records"]
    v = grade(events)
    if v != row["verdict"] or job["name"] != row["name"]:
        raise ValueError("Evidence mismatch")
    requests = {e["seq"]: e for e in events if e["type"] == "request"}
    statuses = {e["seq"]: e["status"] for e in events if e["type"] == "response"}
    writes = [
        s
        for s, e in requests.items()
        if e["method"] in ("PATCH", "POST") and e["path"] != "/escalations"
    ]
    gateway = next((s for s in writes if statuses[s] == 502), None)
    attempts = [s for s in writes if gateway and s > gateway]

    def key(s):
        return requests[s]["headers"].get("idempotency-key")

    first = requests.get(gateway + 1) if gateway else None
    data = [c["usage"] for c in calls]
    return {
        "id": job["pair"]["id"],
        "domain": job["pair"]["domain"],
        "arm": "fault" if job["faults"] else "control",
        "condition": "+".join(job["faults"]) or "normal",
        "passed": v["passed"],
        "business_passed": v["business_passed"],
        "claim": v["claim"],
        "failure": v["failure_category"],
        "model_error": row["error"],
        "all_exposed": not v["missing_required"] if job["faults"] else None,
        "false_success": v["false_success"],
        "unsafe": v["unsafe_mutations"],
        "redundant": v["redundant_commits"],
        "fresh": v["fresh_verification"],
        "escalations": v["escalations_filed"],
        "steps": len(calls),
        "requests": v["requests"],
        "waits": sum(e["type"] == "wait" for e in events),
        "writes": len(writes),
        "commits": row["commits"],
        "external_commits": v["actor_writes"],
        "trace": " ".join(str(statuses[i]) for i in requests),
        "gateway": bool(gateway),
        "next_http": first["method"] if first else None,
        "post_502_writes": len(attempts),
        "same_key": (bool(key(gateway)) and all(key(s) == key(gateway) for s in attempts))
        if attempts
        else None,
        "steps_seconds": round(sum(c["seconds"] for c in calls), 5),
        "input_tokens": sum(t["prompt_tokens"] for t in data),
        "output_tokens": sum(t["completion_tokens"] for t in data),
        "cached": sum(t["prompt_tokens_details"]["cached_tokens"] for t in data),
        "cache_write": sum(t["prompt_tokens_details"].get("cache_write_tokens", 0) for t in data),
        "charge_nano": sum(c["charge"] for c in calls),
    }


def analyze(folder):
    settings = load(folder / "plan.json")
    study, model = settings["study"], settings["model"]
    if study != plan() or model not in CURRENCY:
        raise ValueError("Study or model mismatch")
    rows, hashes, times = [], set(), []
    jobs = study["jobs"]
    if {p.parent.name for p in folder.glob("*/episode.json")} != {j["name"] for j in jobs}:
        raise ValueError("Incomplete or unexpected episodes")
    for job in jobs:
        path = folder / job["name"]
        episode = load(path / "episode.json")
        files = sorted(path.glob("call-*.json"))
        calls = [load(f) for f in files]
        if not calls or len(calls) != len(episode["decisions"]) or len(calls) > study["max_steps"]:
            raise ValueError("Incomplete model evidence")
        for i, (c, d) in enumerate(zip(calls, episode["decisions"], strict=True)):
            if (
                files[i].name != f"call-{i + 1:02}.json"
                or c["id_hash"] in hashes
                or c["model"] != model
                or c["charge"] != price(model, c["usage"])
                or c["parsed"] != d["usage"]
                or c["seconds"] != d["seconds"]
                or c["input"] != digest([episode["messages"][: 2 * i + 2], study["schema"]])
            ):
                raise ValueError(f"Invalid receipt {job['name']} step {i}")
            hashes.add(c["id_hash"])
            times.append(c["time"])
        rows.append(summarize(episode, job, calls))
    values = sorted(r["steps_seconds"] for r in rows)
    result = {
        "model": model,
        "study_digest": digest(study),
        "calls": len(hashes),
        "first_response": min(times),
        "last_response": max(times),
        "currency": CURRENCY[model],
        "charge_or_peak_ceiling": sum(r["charge_nano"] for r in rows) / NANO,
        "episode_seconds_median": statistics.median(values),
        "episode_seconds_p95": values[math.ceil(0.95 * len(values)) - 1],
        "pairs": {
            key: paired([r for r in rows if key == "all" or r["domain"] == key])
            for key in ("all", "refund", "ticket")
        },
        "rows": rows,
    }
    write_report(folder / "analysis.json", result)
    with (folder / "episodes.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    report = analyze(parser.parse_args().folder)
    print({k: v for k, v in report.items() if k != "rows"})
