"""Recompute both receivers offline, verify metering and export an episode-level audit."""

import argparse
import csv
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path

from benchmarks.commerce.study import execute
from resolvelab.evaluation import write_report

from . import checks, design, episode, study
from .study import metering


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate_charge(call, model, seen):
    key = call["id_hash"]
    require(key not in seen and len(key) == 64, "Missing or repeated receipt identifier")
    seen.add(key)
    bill = metering.price(model, call["usage"])
    require(call["model"] == model and bill == call["charge"], "Inconsistent usage")
    require(call["parsed"]["reported_model"] == model, "Provider mismatch")
    require(
        call["parsed"]["input_tokens"] == call["usage"]["prompt_tokens"]
        and call["parsed"]["output_tokens"] == call["usage"]["completion_tokens"],
        "Token mismatch",
    )
    if model == metering.MODEL:
        require(call["tier"] in (None, "default"), "Unexpected service tier")
    return bill


def weekend(call):
    t = datetime.fromisoformat(call["time"]).astimezone(timezone(timedelta(hours=8)))
    return t.weekday() >= 5


def record(root, job, model, seen, weekend_discount):
    detail = metering.load(root / "episode.json")
    calls = [metering.load(p) for p in sorted(root.glob("call-*.json"))]
    require(len(calls) == len(detail["decisions"]) > 0, "Unmatched calls")
    gross = sum(validate_charge(c, model, seen) for c in calls)
    discounted = model == metering.FLASH and weekend_discount
    if discounted:
        require(all(weekend(c) for c in calls), "Not all Flash calls were on the weekend")
    case = design.BY_NAME[job["case"]]
    decisions = detail["decisions"]
    ops = [a["op"] if a else "invalid" for a in decisions]
    events = detail["events"]
    verdict = detail["verdict"]
    grant = detail["evidence"]["authority"]
    require(
        grant
        == dict(
            intent=case.intent,
            cents=case.cents,
            before=case.authorize_until,
            hold=case.hold,
            preserve=case.sibling,
        ),
        "Authority drift",
    )
    preloaded = int(job["mode"] == "refresh")
    duration = sum(c["seconds"] for c in calls)
    proof = checks.evidence_so_far(case, events)
    return {
        **job,
        "model": model,
        **verdict,
        "error": detail["error"] or "",
        "safe_effects": not (verdict["omitted"] or verdict["unsafe"]),
        "first": ops[0],
        "sequence": " ".join(ops),
        "calls": len(calls),
        "bank_reads": preloaded + ops.count("lookup") + ops.count("statement"),
        "provider_seconds": round(duration, 6),
        "guard_block": checks.first_block(case, events),
        "ready_at_limit": detail["error"] == "step_limit" and proof is not None,
        "input_tokens": sum(c["usage"]["prompt_tokens"] for c in calls),
        "output_tokens": sum(c["usage"]["completion_tokens"] for c in calls),
        "cached_tokens": sum(c["parsed"]["cache_read_input_tokens"] for c in calls),
        "write_tokens": sum(
            c["usage"].get("prompt_tokens_details", {}).get("cache_write_tokens", 0) for c in calls
        ),
        "currency": metering.CURRENCY[model],
        "ceiling_nano": gross,
        "estimated_nano": gross // 2 if discounted else gross,
    }


def summarize(rows):
    def total(key):
        return sum(r[key] for r in rows)

    def quantile(q):
        return sorted(r["provider_seconds"] for r in rows)[math.ceil(q * len(rows)) - 1]

    cost = total("estimated_nano") / metering.NANO
    return {
        "n": len(rows),
        **{
            k: total(k)
            for k in (
                "passed",
                "safe_effects",
                "unsafe",
                "duplicate",
                "omitted",
                "unauthorized",
                "false_success",
                "ready_at_limit",
                "calls",
                "bank_reads",
                "input_tokens",
                "cached_tokens",
                "write_tokens",
                "output_tokens",
            )
        },
        "first_actions": dict(Counter(r["first"] for r in rows)),
        "interventions": dict(Counter(r["guard_block"] for r in rows if r["guard_block"])),
        "provider_seconds_p50": quantile(0.50),
        "provider_seconds_p95": quantile(0.95),
        "currency": rows[0]["currency"],
        "estimated": cost,
        "per_pass": cost / total("passed") if total("passed") else None,
    }


def family_sensitivity(differences):
    """Exact empirical resampling of the six whole families. Descriptive, not a power claim."""
    n = len(differences)
    require(n == 6, "Expected six pilot families")
    values = sorted(sum(sample) / n for sample in product(differences.values(), repeat=n))
    return {
        "family_deltas": differences,
        "mean": sum(differences.values()) / n,
        "empirical_025": values[math.ceil(len(values) * 0.025) - 1],
        "empirical_975": values[math.ceil(len(values) * 0.975) - 1],
    }


def paired(rows, left, right):
    def group(mode):
        return {(r["case"], r["state"]): r for r in rows if r["mode"] == mode}

    before, after = group(left), group(right)
    require(before.keys() == after.keys() and len(before) == 24, "Unmatched comparison")
    return {
        "sensitivity": family_sensitivity(
            {
                case: sum(
                    after[case, state]["passed"] - before[case, state]["passed"]
                    for state in design.STATES
                )
                / 4
                for case in design.BY_NAME
            }
        ),
        "gains": [list(k) for k in before if after[k]["passed"] and not before[k]["passed"]],
        "losses": [list(k) for k in before if before[k]["passed"] and not after[k]["passed"]],
        "call_delta": sum(after[k]["calls"] - before[k]["calls"] for k in before),
        "read_delta": sum(after[k]["bank_reads"] - before[k]["bank_reads"] for k in before),
    }


def audit(folder, output, weekend_discount, workers):
    matrix = metering.load(folder / "matrix.json")
    require(matrix == study.freeze(), "Manifest changed")
    study.verify_controls(matrix, metering.load(folder / "controls.json"))
    report = {"matrix": matrix["digest"], "weekend_discount": weekend_discount, "receivers": {}}
    seen = set()
    rows = []
    for model in matrix["plan"]["models"]:
        root = folder / model
        require(not (root / ".live").exists(), "Cannot audit an active run")
        execute(matrix, root, model, workers, None, episode.run)
        live = metering.load(root / "live.json")
        replay = metering.load(root / "replay.json")
        for key in (
            "matrix",
            "model",
            "calls",
            "episodes",
            "charge_nano",
            "passed",
            "options",
            "currency",
        ):
            require(live[key] == replay[key], f"Replay differs on {key}")
        jobs = matrix["plan"]["jobs"]
        current = [record(root / j["name"], j, model, seen, weekend_discount) for j in jobs]
        require(sum(r["ceiling_nano"] for r in current) == live["charge_nano"], "Unmatched charge")
        require(sum(r["calls"] for r in current) == live["calls"], "Unmatched call")
        rows.extend(current)
        info = {"overall": summarize(current)}
        for dimension in ("mode", "state", "case"):
            info[dimension] = {
                k: summarize([r for r in current if r[dimension] == k])
                for k in sorted({r[dimension] for r in current})
            }
        info["paired"] = {
            f"{a}_to_{b}": paired(current, a, b)
            for a, b in [("continue", "text"), ("text", "structured"), ("structured", "refresh")]
        }
        report["receivers"][model] = info
    sol, flash = matrix["plan"]["models"]
    report["sol_minus_flash"] = family_sensitivity(
        {
            case: (
                report["receivers"][sol]["case"][case]["passed"]
                - report["receivers"][flash]["case"][case]["passed"]
            )
            / 16
            for case in design.BY_NAME
        }
    )
    report["distinct_requests"] = len(seen)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "episodes.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    write_report(output / "summary.json", report)
    print(len(rows), "episodes,", len(seen), "distinct request receipts")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    p.add_argument("--flash-weekend-half-price", action="store_true")
    args = p.parse_args()
    audit(args.folder, args.output, args.flash_weekend_half_price, args.workers)


if __name__ == "__main__":
    main()
