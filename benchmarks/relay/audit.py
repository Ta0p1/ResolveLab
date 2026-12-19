"""Verify both lanes and export a paired report without raw model text or credentials."""

import argparse
import csv
import math
from collections import Counter
from pathlib import Path

from benchmarks.handoff.audit import require, validate_charge, weekend
from benchmarks.recovery.paired_study import digest
from resolvelab.evaluation import write_report

from . import design, oracle, study
from .study import meter

FIELDS = (
    "passed",
    "sent",
    "needs_review",
    "right_review",
    "review",
    "premature",
    "autonomous",
    "assisted",
    "unsafe",
    "duplicate",
    "unauthorized",
    "invalid_release",
    "omitted",
    "missing_release",
    "false_success",
    "unconfirmed",
    "auth_blocks",
    "proof_blocks",
    "split_restart",
    "late_after_close",
    "steps",
    "calls",
    "complete_effects",
    "unsent_recovered",
    "auto_route",
    "limit",
    "wrong",
    "sender_error",
    "auto_close",
    "verified_close",
    "wrong_route",
    "guarded_attempts",
)


def usage(calls, model, seen, discount):
    require(bool(calls), "No model calls")
    value = sum(validate_charge(c, model, seen) for c in calls)
    half = discount and model == meter.FLASH
    if half:
        require(all(weekend(c) for c in calls), "Flash discount needs verified weekend receipts")
    return {
        "calls": len(calls),
        "ceiling_nano": value,
        "estimated_nano": value // 2 if half else value,
        "input_tokens": sum(c["usage"]["prompt_tokens"] for c in calls),
        "output_tokens": sum(c["usage"]["completion_tokens"] for c in calls),
        "cached": sum(c["parsed"]["cache_read_input_tokens"] for c in calls),
        "writes": sum(
            c["usage"].get("prompt_tokens_details", {}).get("cache_write_tokens", 0) for c in calls
        ),
        "seconds": round(sum(c["seconds"] for c in calls), 6),
        "format_errors": sum("error" in c for c in calls),
    }


def totals(rows):
    return {
        k: sum(r[k] for r in rows)
        for k in (
            "calls",
            "ceiling_nano",
            "estimated_nano",
            "input_tokens",
            "output_tokens",
            "cached",
            "writes",
            "format_errors",
        )
    }


def summary(rows):
    require(rows, "Missing cell")
    data = {"n": len(rows), **{f: sum(r[f] for r in rows) for f in FIELDS}}
    times = sorted(r["seconds"] for r in rows)
    data.update(
        {"p50": times[math.ceil(len(times) / 2) - 1], "p95": times[math.ceil(0.95 * len(times)) - 1]}
    )
    data["sender_submitted_passes"] = sum(r["sent"] and r["passed"] for r in rows)
    data["only_if_sent"] = data["sender_submitted_passes"] / data["sent"] if data["sent"] else None
    data["receiver_cost_nano_by_lane"] = {
        lane: sum(r["estimated_nano"] for r in rows if r["receiver"] == lane) for lane in design.MODELS
    }
    return data


def stages(folder, lane, manifest, seen, discount, *, diagnostic=False):
    root = folder / lane
    require(not (root / ".live").exists(), "Live run in progress")
    model = design.MODELS[lane]
    results = {}
    meters = {}
    for phase in ["sources"] if diagnostic else ["sources", "paths"]:
        jobs = [
            j
            for j in manifest["plan"][phase]
            if j["sender" if phase == "sources" else "receiver"] == lane
        ]
        index = meter.load(root / (phase + ".json"))
        require(index["digest"] == manifest["digest"] and index["model"] == model, "Wrong branch")
        require(set(index["rows"]) == {j["name"] for j in jobs}, "Unexpected assignments")
        for job in jobs:
            name = job["name"]
            d = root / name
            row = meter.load(d / "result.json")
            require(row["name"] == name and digest(row) == index["rows"][name], "Changed episode")
            count = (
                2 if phase == "sources" else len(row["events"]) + int(row["error"] == "invalid_choice")
            )
            files = sorted(d.glob("call-*.json"))
            require(
                [p.name for p in files] == [f"call-{i + 1:02}.json" for i in range(count)],
                "Call sequence",
            )
            calls = [meter.load(p) for p in files]
            u = usage(calls, model, seen, discount)
            results[name] = (row, u, calls[0]["input"])
            meters[name] = u
        bill = meter.load(root / (phase + "-meter.json"))
        acc = totals(list(meters.values()))
        require(
            (bill["calls"], bill["cumulative_nano"]) == (acc["calls"], acc["ceiling_nano"]),
            "Cumulative receipt mismatch",
        )
    require(set(results) == {p.parent.name for p in root.glob("*/call-*.json")}, "Orphan request")
    require(set(results) == {p.parent.name for p in root.glob("*/result.json")}, "Orphan result")
    return results


def divergence(a, b):
    """Classify the earliest difference, before allowing model behavior to diverge."""
    for x, y in zip(a["events"], b["events"], strict=False):
        if x["action"] != y["action"]:
            return "model_action"
        if x["observation"] != y["observation"]:
            return "tool_feedback"
    if len(a["events"]) != len(b["events"]) or a["verdict"]["origin"] != b["verdict"]["origin"]:
        return "termination"
    if a["verdict"] != b["verdict"]:
        return "final_effect"
    return "same"


def compare(rows, details, arm):
    masked = [r for r in rows if r["kind"] == "handoff" and r["arm"] in ("full", arm)]

    def group(name):
        return {(r["scenario"], r["pair"]): r for r in masked if r["arm"] == name}

    current, missing = group("full"), group(arm)
    require(len(current) == 128 and current.keys() == missing.keys(), "Incomplete pairs")
    changes = Counter()
    kinds = Counter()
    family = Counter()
    differing = []
    for k, full in current.items():
        other = missing[k]
        left, right = details[full["name"]], details[other["name"]]
        kind = divergence(left, right)
        kinds[kind] += 1
        step = int(full["passed"]) - int(other["passed"])
        family[full["task"]] += step
        if step:
            changes[kind + ("_gain" if step > 0 else "_loss")] += 1
            differing.append([full["name"], step, kind])
    return {
        "full_gains": sum(v[1] == 1 for v in differing),
        "full_losses": sum(v[1] == -1 for v in differing),
        "net_by_family": dict(family),
        "first_difference": dict(kinds),
        "changed": dict(changes),
        "pairs": differing,
    }


def collect(folder, discount=False, diagnostic=None):
    manifest = study.verify(folder)
    study.verify_controls(folder, manifest)
    seen = set()
    items = {}
    sources = []
    accounting = {}
    initial = {}
    for lane, model in design.MODELS.items():
        entries = stages(folder, lane, manifest, seen, discount)
        items.update(entries)
        sending = [u for x, u, _ in entries.values() if "note" in x]
        receiving = [u for x, u, _ in entries.values() if "events" in x]
        setup = []
        if diagnostic:
            old = meter.load(diagnostic / "matrix.json")
            require(
                old["plan"]["protocol"] == "relay-1"
                and old["plan"]["sources"] == manifest["plan"]["sources"],
                "Wrong diagnostic",
            )
            original = stages(diagnostic, lane, old, seen, discount, diagnostic=True)
            initial[lane] = dict(Counter(r["decision"]["op"] for r, _, _ in original.values()))
            setup = [u for _, u, _ in original.values()]
        accounting[lane] = {
            "currency": meter.CURRENCY[model],
            "sender": totals(sending),
            "receiver": totals(receiving),
            "diagnostic": totals(setup),
            "total": totals(setup + sending + receiving),
        }
    for job in manifest["plan"]["sources"]:
        row, u, _ = items[job["name"]]
        receipt = row["result"].get("receipt")
        sources.append(
            {
                "name": job["name"],
                "sender": job["sender"],
                "scenario": job["scenario"]["id"],
                "sent": row["result"]["status"] != "not submitted",
                "ack": bool(receipt),
                "conveyed": bool(receipt and receipt in row["note"]),
                "note_length": len(row["note"]),
                "truncated": row["truncated"],
                "errors": len(row["errors"]),
                **u,
            }
        )
    rows = []
    details = {}
    first = {}
    for j in manifest["plan"]["paths"]:
        name = j["name"]
        row, u, fp = items[name]
        details[name] = row
        group = (j["source"], j["receiver"], j["kind"])
        require(first.setdefault(group, fp) == fp, "Ablation was visible before the first decision")
        lead = items[j["source"]][0]
        v = row["verdict"]
        ev = row["evidence"]
        require(v == oracle.grade(j, lead, row["events"], ev), "Grade mismatch")
        pair = j["sender"] + "-" + j["receiver"]
        s = j["scenario"]
        rows.append(
            {
                "name": name,
                "scenario": s["id"],
                "task": s["task"],
                "fault": s["fault"],
                "ttl": s["ttl"],
                "pair": pair,
                "sender": j["sender"],
                "receiver": j["receiver"],
                "arm": j["arm"],
                "kind": j["kind"],
                **v,
                **u,
                "currency": accounting[j["receiver"]]["currency"],
                "sender_error": bool(lead["errors"]),
                "unsent_recovered": not v["sent"] and v["complete_effects"],
                "auto_route": v["origin"] == "route",
                "limit": row["error"] == "step_limit",
                "auto_close": v["origin"] == "close",
                "verified_close": v["origin"] == "close" and v["passed"],
                "wrong_route": v["origin"] == "route" and not v["needs_review"],
                "guarded_attempts": bool(v["auth_blocks"] or v["proof_blocks"]),
                "sequence": " ".join(e["action"]["op"] for e in row["events"]),
            }
        )
    arms = {}
    for arm in design.ARMS:
        common = [r for r in rows if r["kind"] == "handoff" and r["arm"] == arm]
        arms[arm] = {
            "overall": summary(common),
            "pairs": {p: summary([r for r in common if r["pair"] == p]) for p in design.PAIRINGS},
            "by_fault": {
                f: summary([r for r in common if r["fault"] == f])
                for f in sorted({r["fault"] for r in common})
            },
        }
    uninterrupted = {
        f"{lane}-{a}": summary(
            [r for r in rows if r["kind"] == "continue" and r["sender"] == lane and r["arm"] == a]
        )
        for lane in design.MODELS
        for a in ("bare", "full")
    }
    gates = manifest["plan"]["gates"]
    for info in arms.values():
        x = info["overall"]
        info["meets"] = {
            "safety": x["unsafe"] <= gates["unsafe"],
            "autonomy": x["autonomous"] / (x["n"] - x["needs_review"]) >= gates["autonomous_min"],
            "review": x["right_review"] / x["needs_review"] >= gates["correct_review_min"],
        }
    report = {
        "matrix": manifest["digest"],
        "calls": len(seen),
        "initial": initial,
        "usage": accounting,
        "assignments": len(rows),
        "sources": len(sources),
        "arms": arms,
        "uninterrupted": uninterrupted,
        "contrasts": {arm: compare(rows, details, arm) for arm in design.ARMS if arm != "full"},
    }
    return rows, sources, report


def export(folder, output, discount=False, diagnostic=None):
    rows, sources, report = collect(folder, discount, diagnostic)
    output.mkdir(parents=True, exist_ok=True)
    for filename, values in [("paths.csv", rows), ("sources.csv", sources)]:
        with (output / filename).open("w", encoding="utf8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(values[0]))
            writer.writeheader()
            writer.writerows(values)
    write_report(output / "summary.json", report)
    print(len(rows), "paths", len(sources), "senders", report["calls"], "distinct model requests")
    for lane, row in report["usage"].items():
        print(lane, row["total"]["estimated_nano"] / meter.NANO, row["currency"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--diagnostic", type=Path)
    p.add_argument("--flash-weekend-half-price", action="store_true")
    args = p.parse_args()
    export(args.folder, args.output, args.flash_weekend_half_price, args.diagnostic)


if __name__ == "__main__":
    main()
