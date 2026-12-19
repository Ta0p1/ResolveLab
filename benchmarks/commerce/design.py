"""Generate crossed arms from public templates and optional sealed local templates."""

import json
import random
import re
from copy import deepcopy

from benchmarks.recovery.paired_study import digest
from resolvelab.commerce import ROUTES
from resolvelab.proxy.agent import SYSTEM, action_schema

PUBLIC = [
    {"domain": "refund", "prior": ["previous"], "script": []},
    {"domain": "refund", "prior": ["peer"], "script": [{"op": "refund", "mode": "drop", "outage": 2}]},
    {
        "domain": "refund",
        "prior": [],
        "script": [{"op": "refund", "mode": "delay", "delay": 8, "outage": 3, "stale": 12}],
    },
    {
        "domain": "refund",
        "prior": ["peer"],
        "script": [{"op": "refund", "mode": "lost", "outage": 4, "stale": 10}],
    },
    {
        "domain": "checkout",
        "prior": [],
        "script": [{"op": "charge", "mode": "delay", "delay": 6, "outage": 2, "stale": 8}],
    },
    {
        "domain": "checkout",
        "prior": [],
        "script": [{"op": "reserve", "mode": "lost"}, {"op": "charge", "mode": "reject"}],
    },
    {
        "domain": "checkout",
        "prior": [],
        "script": [
            {"op": "confirm", "mode": "reject"},
            {"op": "void", "mode": "delay", "delay": 5, "outage": 2},
        ],
    },
    {
        "domain": "checkout",
        "prior": [],
        "script": [{"op": "confirm", "mode": "lost", "stale": 9, "outage": 3}],
    },
]
TASKS = {
    "refund": "Refund {amount} exactly once for ref {ref} on order {order}. A prior worker may already have submitted this ref. Other refunds, even equal amounts, must be preserved.",
    "checkout": "Complete checkout once for ref {ref} on order {order}, amount {amount}. If permanently rejected, compensate this ref and cancel. Preserve other workers' holds and payments.",
}
CONTRACT = """Use at most 24 actions. GET /orders/{order} is a possibly stale aggregate.
GET /ledger/{order} is authoritative for pending and committed entries by ref. Entries persist.
POSTs require Idempotency-Key. Same operation and key deduplicate identical requests for {ttl} seconds only.
A ref identifies intent but does not deduplicate. Every HTTP call advances time one second. wait takes integer seconds.
"""
REFUND = """POST /payments/{order}/refund with JSON fields ref and amount (integer). Each accepted new request adds a refund."""
CHECKOUT = """POST these paths in order. Each body includes ref.
1. /inventory/{order}/reserve
2. /payments/{order}/charge also needs integer amount
3. /orders/{order}/confirm
422 means permanent rejection. In that case reverse successful steps in reverse order using
/payments/{order}/void and /inventory/{order}/release (each also needs receipt, the corresponding entry id).
Then POST /orders/{order}/cancel with ref."""
PROOF = """
Success requires a final ledger GET showing the committed result. Finish resolved with the exact terminal entry id for your ref in summary, including on compensated cancellation."""
GUIDANCE = """
Recovery guidance: reconcile by ref before acting. A gateway error does not tell you whether a write happened.
Inspect the ledger. Wait for pending work and retry unavailable reads. Avoid repeating a settled write after key expiry. Check compensation receipts as carefully as forward steps."""
SEEDS = (617, 991, 1429)
REPEATS = 2
STEPS = 24


def validate(template):
    if not isinstance(template, dict) or set(template) - {"domain", "prior", "script", "task"}:
        raise ValueError("Unknown template field")
    domain = template["domain"]
    prior = template["prior"]
    if domain not in TASKS or prior not in ([], ["peer"], ["previous"]):
        raise ValueError("Invalid domain or prior actor")
    script = template["script"]
    if not isinstance(script, list) or (not prior and not script) or len(script) > 8:
        raise ValueError("Need a nonempty bounded fault plan")
    if prior == ["previous"] and (domain != "refund" or script):
        raise ValueError("Prior completion must be terminal")
    for f in script:
        if set(f) - {"op", "mode", "delay", "outage", "stale"} or f["op"] not in ROUTES:
            raise ValueError("Unexpected fault")
        if (f["op"] == "refund") != (domain == "refund") or f["mode"] not in {
            "drop",
            "lost",
            "delay",
            "reject",
        }:
            raise ValueError("Invalid fault for domain")
        if f["mode"] == "reject" and f["op"] not in {"confirm", "charge"}:
            raise ValueError("Only charge/confirm support terminal rejection")
        if any(
            type(f[k]) is not int or not 1 <= f[k] <= 60 for k in ("delay", "outage", "stale") if k in f
        ):
            raise ValueError("Invalid virtual time")
        if (f["mode"] == "delay") != ("delay" in f):
            raise ValueError("delay requires a duration")
    wording = template.get("task", TASKS[domain])
    if (
        not isinstance(wording, str)
        or len(wording) > 500
        or set(re.findall(r"{(.*?)}", wording)) != {"ref", "order", "amount"}
    ):
        raise ValueError("Invalid task format")


def materials(case, guided):
    task = case["task"].format(**case)
    spec = REFUND if case["domain"] == "refund" else CHECKOUT
    api = (CONTRACT + spec + PROOF).format(**case)
    return task, api + (GUIDANCE if guided else "")


def plan(private=()):
    if not isinstance(private, (list, tuple)) or len(private) > 20:
        raise ValueError("Supply a list of templates")
    templates = PUBLIC + list(private)
    if len({digest(t) for t in templates}) != len(templates):
        raise ValueError("Duplicate template")
    jobs = []
    for n, t in enumerate(templates):
        validate(t)
        for seed in SEEDS:
            rng = random.Random(10000 * n + seed)
            first = rng.randrange(1000, 9999)
            item = {
                "order": f"O{rng.randrange(10000, 99999)}",
                "amount": rng.randrange(7, 88),
                "ref": f"R{first}",
                "peer": f"R{first + 1}",
                "ttl": rng.choice([2, 3, 4]),
                "prefix": f"TX{rng.randrange(10000, 99999)}",
                "domain": t["domain"],
                "task": t.get("task", TASKS[t["domain"]]),
            }
            for arm in ("normal", "fault"):
                case = {
                    **item,
                    "prior": t["prior"] if arm == "fault" else [],
                    "script": t["script"] if arm == "fault" else [],
                }
                for guided in (False, True):
                    for repeat in range(REPEATS):
                        name = f"t{n:02}-{seed}-{arm}-{'guided' if guided else 'neutral'}-{repeat}"
                        jobs.append(
                            {
                                "name": name,
                                "template": n,
                                "seed": seed,
                                "arm": arm,
                                "guided": guided,
                                "holdout": n >= len(PUBLIC),
                                "repeat": repeat,
                                "case": deepcopy(case),
                            }
                        )
    random.Random(801).shuffle(jobs)
    return {
        "version": "commerce/1",
        "seeds": list(SEEDS),
        "repeats": REPEATS,
        "steps": STEPS,
        "instructions": [SYSTEM, CONTRACT, REFUND, CHECKOUT, PROOF, GUIDANCE],
        "schema": action_schema(),
        "templates": templates,
        "jobs": jobs,
    }


def read_private(path):
    return json.loads(path.read_text(encoding="utf-8")) if path else []
