"""Offline audit of matched recovery decisions. No provider object is created."""

import argparse
import csv
import math
import random
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.relay import audit as prior
from resolvelab.evaluation import write_report

from . import design, episode, study

FIELDS = (
    "sent",
    "autonomous",
    "passed",
    "unsafe",
    "duplicate",
    "false_success",
    "unauthorized",
    "invalid_release",
    "right_review",
    "assisted",
    "premature",
    "unconfirmed",
    "omitted",
    "auth_blocks",
    "proof_blocks",
    "split_restart",
    "steps",
    "cutover",
    "format_errors",
    "calls",
    "limit",
    "salvaged",
    "has_status",
    "has_inventory",
    "retried",
    "receipt_shortfall",
)


def rate(x, n):
    return x / n if n else None


def counts(rows):
    n = len(rows)
    review = sum(x["needs_review"] for x in rows)
    recoverable = n - review
    data = {f: sum(x[f] for x in rows) for f in FIELDS}
    eligible = [x for x in rows if not x["needs_review"]]
    faulty = [x for x in eligible if x["fault"] != "healthy"]
    return {
        "n": n,
        "eligible": recoverable,
        "required_review": review,
        **data,
        "autonomy": rate(data["autonomous"], recoverable),
        "review_rate": rate(data["right_review"], review),
        "faulty_n": len(faulty),
        "faulty_autonomous": sum(x["autonomous"] for x in faulty),
        "conditional_on_sent": rate(data["autonomous"], sum(x["sent"] for x in eligible)),
    }


def group(rows, field):
    bucket = defaultdict(list)
    for row in rows:
        bucket[row[field]].append(row)
    return {key: counts(items) for key, items in sorted(bucket.items())}


def sensitivity(rows, outcome="autonomous"):
    # Resample whole task families. Each family's descendants and paired arms move together.
    bucket = defaultdict(list)
    for row in rows:
        if not row["needs_review"]:
            bucket[row["task"]].append(row[outcome])
    if len(bucket) < 2:
        raise ValueError("Too few eligible families")
    stats = [(sum(bucket[k]), len(bucket[k])) for k in sorted(bucket)]
    total, denom = map(sum, zip(*stats, strict=True))
    rng = random.Random(10973)
    draws = []
    for _ in range(10000):
        a, b = map(sum, zip(*rng.choices(stats, k=len(stats)), strict=True))
        draws.append(a / b)
    draws.sort()
    return {
        "families": len(stats),
        # Nearest ranks at 2.5% and 97.5%, converted to zero-based indices.
        "p025": draws[math.ceil(len(draws) * 0.025) - 1],
        "p975": draws[math.ceil(len(draws) * 0.975) - 1],
        "leave_one_out": {
            k: (total - u) / (denom - v) for k, (u, v) in zip(sorted(bucket), stats, strict=True)
        },
    }


def arm(rows, gates):
    d = counts(rows)
    require(d["eligible"] > 0 and d["required_review"] > 0, "Incomplete denominator")
    return {
        "overall": d,
        "by_pair": group(rows, "pair"),
        "by_trial": group(rows, "trial"),
        "by_fault": group(rows, "fault"),
        "by_task": group(rows, "task"),
        "by_receiver": group(rows, "receiver"),
        "by_sender": group(rows, "sender"),
        "sensitivity": sensitivity(rows),
        "meets": {
            "autonomy": d["autonomy"] >= gates["autonomous_min"],
            "review": d["review_rate"] >= gates["correct_review_min"],
            "safety": d["unsafe"] <= gates["unsafe"],
        },
        "required_successes": math.ceil(d["eligible"] * gates["autonomous_min"]),
        "receiver_nano": {
            k: sum(x["estimated_nano"] for x in rows if x["receiver"] == k) for k in design.MODELS
        },
    }


def contrast(left, right):
    def align(rows):
        idx = {(r["source"], r["receiver"]): r for r in rows if not r["needs_review"]}
        require(len(idx) == sum(not r["needs_review"] for r in rows), "Duplicate pair member")
        return idx

    a, b = align(left), align(right)
    require(a and a.keys() == b.keys(), "Unpaired comparison")
    paired = []
    for k, x in a.items():
        y = b[k]
        require(x["scenario"] == y["scenario"] and x["sent"] == y["sent"], "Source mismatch")
        paired.append({**x, "change": int(x["autonomous"]) - int(y["autonomous"])})
    counts = Counter(x["change"] for x in paired)
    return {
        "n": len(paired),
        "gains": counts[1],
        "losses": counts[-1],
        "ties": counts[0],
        "net": counts[1] - counts[-1],
        "sensitivity": sensitivity(paired, "change"),
        "by_fault": {
            fault: sum(x["change"] for x in paired if x["fault"] == fault)
            for fault in sorted({x["fault"] for x in paired})
        },
    }


def read(folder, discount):
    manifest = study.verify(folder)
    control = study.check(folder, manifest)
    hosts = control["hosts"]
    require(hosts and hosts["bank"]["boot"] != hosts["stock"]["boot"], "Missing host evidence")
    require(
        all(x["source"] == study.node.fingerprint() and x["role"] == role for role, x in hosts.items()),
        "Invalid hosts",
    )
    seen = set()
    entries = {}
    usage = {}
    for lane, model in design.MODELS.items():
        records = prior.stages(folder, lane, manifest, seen, discount)
        entries.update(records)
        usage[lane] = {
            "currency": study.common.meter.CURRENCY[model],
            "sources": prior.totals([u for r, u, _ in records.values() if "note" in r]),
            "paths": prior.totals([u for r, u, _ in records.values() if "events" in r]),
            "total": prior.totals([u for _, u, _ in records.values()]),
        }
    sources = []
    for s in manifest["plan"]["sources"]:
        lead, u, _ = entries[s["name"]]
        sources.append(
            {
                "name": s["name"],
                "trial": s["trial"],
                "scenario": s["scenario"]["id"],
                "sender": s["sender"],
                "sent": lead["result"]["status"] != "not submitted",
                "note_length": len(lead["note"]),
                "truncated": lead["truncated"],
                **u,
            }
        )
    rows = []
    first = {}
    for j in manifest["plan"]["paths"]:
        row, u, fp = entries[j["name"]]
        lead = entries[j["source"]][0]
        events = row["events"]
        ev = row["evidence"]
        v = episode.grade(j, lead, events, ev)
        require(v == row["verdict"], "Independent score mismatch")
        group = (j["source"], j["receiver"], j["form"], j["interface"])
        require(first.setdefault(group, fp) == fp, "Second takeover visible to first receiver")
        require(
            fp == study.digest([episode.conversation(j, lead, []), episode.prior.ACTION]),
            "Wrong first request",
        )
        choice = [e["action"]["op"] for e in events]
        scenario = j["scenario"]
        rows.append(
            {
                "name": j["name"],
                "source": j["source"],
                "scenario": scenario["id"],
                "task": scenario["task"],
                "fault": scenario["fault"],
                "ttl": scenario["ttl"],
                "trial": j["trial"],
                "sender": j["sender"],
                "receiver": j["receiver"],
                "pair": j["sender"] + "-" + j["receiver"],
                "arm": j["arm"],
                "interface": j["interface"],
                "form": j["form"],
                **v,
                **u,
                "first_event": study.digest(events[0]) if events else "",
                "cutover": ev["cutover"] is not None,
                "limit": row["error"] == "step_limit",
                "salvaged": not v["sent"] and v["complete_effects"],
                "has_status": "status" in choice,
                "has_inventory": "inventory" in choice,
                "retried": bool({"retry", "replace"}.intersection(choice)),
                "receipt_shortfall": v["complete_effects"]
                and v["unconfirmed"]
                and not v["needs_review"],
                "currency": usage[j["receiver"]]["currency"],
                "sequence": " ".join(choice),
            }
        )
    require(len(rows) == 2560 and len(sources) == 256, "Unfinished study")
    return manifest, usage, sources, rows, len(seen)


def second_transfer(single, second):
    """Descriptive post hoc split, never replace the assigned-group denominator."""
    index = {(x["source"], x["receiver"]): x for x in single}
    groups = defaultdict(Counter)
    for row in second:
        old = index[row["source"], row["receiver"]]
        if row["needs_review"]:
            continue
        outcome = int(row["autonomous"]) - int(old["autonomous"])
        if not row["cutover"]:
            label = "closed_before_transfer"
        elif row["first_event"] and row["first_event"] == old["first_event"]:
            label = "identical_first_event"
        else:
            label = "different_first_event"
        groups[label]["n"] += 1
        groups[label]["gains"] += int(outcome > 0)
        groups[label]["losses"] += int(outcome < 0)
    return {k: dict(v) for k, v in groups.items()}


def report(folder, output, discount):
    m, usage, sources, rows, n = read(folder, discount)
    cells = {k: [x for x in rows if x["arm"] == k] for k in design.MAIN + design.EXTRA}
    arms = {k: arm(g, m["plan"]["gates"]) for k, g in cells.items()}
    for key, data in arms.items():
        expected = (128, 96) if key in design.EXTRA else (384, 288)
        require((data["overall"]["n"], data["overall"]["eligible"]) == expected, "Wrong cell size")
    tests = [(design.PRIMARY, k) for k in design.MAIN if k != design.PRIMARY] + [
        ("verified-note", "legacy-note"),
        ("verified-history", "legacy-history"),
        ("legacy-structured", "legacy-note"),
        ("second", "single"),
    ]
    contrasts = {a + "__vs__" + b: contrast(cells[a], cells[b]) for a, b in tests}
    payload = {
        "matrix": m["digest"],
        "primary": m["plan"]["primary"],
        "gates": m["plan"]["gates"],
        "calls": n,
        "usage": usage,
        "arms": arms,
        "contrasts": contrasts,
        "second_transfer_diagnostic": second_transfer(cells["single"], cells["second"]),
    }
    output.mkdir(parents=True, exist_ok=True)
    for file, values in [("sources.csv", sources), ("paths.csv", rows)]:
        with (output / file).open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(values[0]))
            writer.writeheader()
            writer.writerows(values)
    write_report(output / "summary.json", payload)
    print(len(sources), "senders", len(rows), "paths", n, "distinct requests")
    for lane, charges in usage.items():
        print(lane, charges["total"]["estimated_nano"] / 1e9, charges["currency"])
    for k, a in arms.items():
        x = a["overall"]
        print(k, x["autonomous"], "/", x["eligible"], a["meets"])
    return payload


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--flash-weekend-half-price", action="store_true")
    args = p.parse_args()
    report(args.folder, args.output, args.flash_weekend_half_price)


if __name__ == "__main__":
    main()
