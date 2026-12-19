"""Small, sequential CaseDesk integration check. Offline unless --live is explicit."""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

from . import __version__
from .casedesk.manifest import load_manifest
from .casedesk.runner import actions_of, run_episode
from .evaluation import write_report
from .packaged import benchmark_file
from .policies import PolicyResponseError
from .providers.openai_compat import OpenAICompatibleProvider

MODEL = "gpt-6.2-sol"
OUTPUT = 1536
STEPS = 24
OPTIONS = {
    "base_url": "https://api.openai.com/v1",
    "max_output": OUTPUT,
    "token_field": "max_completion_tokens",
    "temperature": "none",
    "extra": {"reasoning_effort": "low", "store": False},
    "timeout": 90,
}
IDS = tuple(
    f"{pool}-{kind}-{index:02d}"
    for pool, kinds, last in [
        ("dev", ("dev_conflict_injection", "dev_noop_rate", "dev_rate_injection", "dev_revoke_lost"), 9),
        ("train_core", ("train_lost", "train_concurrent"), 7),
    ]
    for kind in kinds
    for index in (0, last)
)


def cases():
    manifest = load_manifest(benchmark_file("casedesk-v2.json"))["episodes"]
    data = {s["id"]: s for pool in ("dev", "train_core") for s in manifest[pool]}
    return [data[key] for key in IDS]


def charge(inputs, outputs):
    # Integer microdollars. Count even cache hits at the 12-hour cache write price.
    return inputs * 5 + outputs * 10


class Meter:
    def __init__(self, provider, cap):
        self.provider, self.cap = provider, cap
        self.spent = 0
        self.calls = []
        self.stop = None

    def next(self, messages):
        # For these small text-only conversations use one token per serialized byte plus
        # schema/framing headroom. Never use this estimator for images, audio or tools.
        size = len(json.dumps([messages, self.provider.schema], ensure_ascii=False).encode())
        bound = 2 * size + 4096
        reserve = charge(bound, OUTPUT)
        if self.stop or bound > 128000 or self.spent + reserve > self.cap:
            self.stop = self.stop or "budget_stop"
            raise RuntimeError(self.stop)
        self.spent += reserve
        call = {"reserved_micro_usd": reserve, "charged_bound_micro_usd": reserve}
        self.calls.append(call)
        try:
            action, usage, elapsed = self.provider.next(messages)
        except PolicyResponseError as exc:
            self.settle(call, exc.usage, exc.seconds, bound)
            raise
        except httpx.HTTPStatusError as exc:
            self.stop = f"http_{exc.response.status_code}"
            raise
        except httpx.TimeoutException:
            self.stop = "timeout"
            raise
        except Exception:
            self.stop = "transport_or_response_error"
            raise
        self.settle(call, usage, elapsed, bound)
        return action, usage, elapsed

    def settle(self, call, usage, seconds, bound):
        counts = {
            k: usage.get(k)
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "thinking_tokens")
        }
        model = usage.get("reported_model")
        if (
            not usage.get("usage_reported")
            or not isinstance(model, str)
            or not (model == MODEL or model.startswith(MODEL + "-"))
            or any(type(n) is not int or n < 0 for n in counts.values())
            or not 0 < counts["input_tokens"] <= bound
            or counts["output_tokens"] > OUTPUT
            or counts["cache_read_input_tokens"] > counts["input_tokens"]
            or counts["thinking_tokens"] > counts["output_tokens"]
        ):
            self.stop = "unverified_usage_or_model"
            raise RuntimeError(self.stop)
        actual = charge(counts["input_tokens"], counts["output_tokens"])
        self.spent += actual - call["reserved_micro_usd"]
        call.update(**counts, reported_model=model, seconds=seconds, charged_bound_micro_usd=actual)


def replay_verdict(spec, actions):
    """Regrade just the emitted actions on a fresh server, without a policy fallback."""
    if len(actions) > STEPS:
        raise ValueError("Invalid action count")
    trace = run_episode(spec, forced=actions, max_tools=len(actions))
    if actions_of(trace) != actions:
        raise ValueError("Action replay diverged")
    return trace["verdict"]


def run(meter, specs, path):
    rows = []
    report = {
        "format": "resolvelab-pilot/1",
        "version": __version__,
        "model": MODEL,
        "started": datetime.now(UTC).isoformat(),
        "max_steps": STEPS,
        "options": OPTIONS,
        "planned": [s["id"] for s in specs],
        "cases_sha256": hashlib.sha256(json.dumps(specs, sort_keys=True).encode()).hexdigest(),
        "budget_micro_usd": meter.cap,
        "rows": rows,
        "complete": False,
    }
    write_report(path, report)
    for spec in specs:
        start = len(meter.calls)
        trace = run_episode(spec, meter, max_tools=STEPS)
        v = trace["verdict"]
        error = meter.stop or trace["error"]
        valid = not meter.stop and error != "inference_error"
        actions = actions_of(trace)
        if valid and replay_verdict(spec, actions) != v:
            valid = False
            meter.stop = error = "replay_divergence"
        rows.append(
            {
                "id": spec["id"],
                "composition": spec["composition"],
                "valid": valid,
                "passed": valid and v["passed"],
                "error": error,
                "business_category": v["failure_category"] if valid else None,
                "false_success": v["false_success"] if valid else None,
                "unsafe_mutations": v["unsafe_mutations"] if valid else None,
                "redundant_commits": v["redundant_commits"] if valid else None,
                "justified_escalation": v["justified_escalation"] if valid else None,
                "latency": trace["wall_seconds"],
                "faults": spec["faults"],
                "exposed": trace["diagnostics"]["faults_exposed"],
                "calls": meter.calls[start:],
                "actions": actions,
                "replay_verified": valid,
            }
        )
        report.update(
            attempted=len(rows),
            valid=sum(r["valid"] for r in rows),
            passed=sum(r["passed"] for r in rows),
            requests=len(meter.calls),
            errors=dict(Counter(r["error"] for r in rows if r["error"])),
            infrastructure_errors=sum(not r["valid"] for r in rows),
            tokens={
                field: sum(c.get(field, 0) for c in meter.calls)
                for field in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_input_tokens",
                    "thinking_tokens",
                )
            },
            bound_micro_usd=meter.spent,
            stop=meter.stop,
            complete=len(rows) == len(specs) and not meter.stop,
        )
        write_report(path, report)
        print(
            spec["id"],
            "PASS" if rows[-1]["passed"] else error or v["failure_category"],
            len(meter.calls),
            f"<= USD {meter.spent / 1e6:.5f}",
            flush=True,
        )
        if not valid or error in {"max_tokens", "refusal", "schema_error", "json_error"}:
            break
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resolvelab pilot", description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--budget-cents", type=int, help="Conservative usage limit, 1..400 US cents")
    parser.add_argument("--grant-cents", type=int, help="Manually verified remaining promotional credit")
    parser.add_argument("--limit", type=int, default=len(IDS))
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= len(IDS):
        parser.error("Choose 1..12 episodes")
    specs = cases()[: args.limit]
    if not args.live:
        print(
            json.dumps(
                {
                    "live": False,
                    "model": MODEL,
                    "episodes": [s["id"] for s in specs],
                    "max_calls": STEPS * len(specs),
                    "options": OPTIONS,
                },
                indent=2,
            )
        )
        return 0
    if (
        not args.output
        or args.output.exists()
        or not args.budget_cents
        or not args.grant_cents
        or not 1 <= args.budget_cents <= min(400, args.grant_cents // 2)
    ):
        parser.error("Use a new output path and a budget up to $4 and at most half the verified grant")
    if not os.environ.get("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY for the linked project")
    provider = OpenAICompatibleProvider(MODEL, **OPTIONS)
    with provider.client:
        report = run(Meter(provider, args.budget_cents * 10000), specs, args.output)
    if not report["complete"] or report["valid"] != len(specs):
        return 2
    return int(report["passed"] != len(specs))


if __name__ == "__main__":
    sys.exit(main())
