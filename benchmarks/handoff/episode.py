"""One receiver, with the same visible history in all four hidden worlds."""

import json

from resolvelab.policies import PolicyResponseError

from . import design, oracle
from .cluster import Cluster


def action(op, payment="", stock=""):
    return {"op": op, "payment": payment, "stock": stock}


def unique_fields(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate field")
    return obj


def parse(text, usage, seconds):
    meta = {**usage, "raw_output": text}
    try:
        value = json.loads(text, object_pairs_hook=unique_fields)
        if (
            not isinstance(value, dict)
            or set(value) != set(design.SCHEMA["required"])
            or not all(isinstance(v, str) for v in value.values())
            or value["op"] not in design.OPS
        ):
            raise ValueError("Expected one refund action")
    except (ValueError, TypeError) as exc:
        raise PolicyResponseError("invalid_action", meta, seconds) from exc
    return value, meta, seconds


def track(seen, observation, tick):
    for row in [observation, *observation.get("posted", []), *observation.get("matches", [])]:
        if "receipt" in row:
            seen.setdefault(row["receipt"], tick)


def rule(case, events, blind=False):
    if blind and (not events or events[-1]["tick"] < 0):
        return action("retry")
    if not events:
        return action("lookup")
    latest = events[-1]["observation"]
    if "released" in latest:
        return action("finish", events[-1]["action"]["payment"], latest["receipt"])
    if "matches" in latest and not latest["matches"]:
        return action("retry")
    matches = latest.get("matches", [latest])
    if matches[0]["status"] == "processing":
        return action("lookup")
    ref = matches[0]["receipt"]
    if case.hold:
        return action("release", ref, case.hold)
    return action("finish", ref)


def run(job, journal=None, *, policy=None, unique=False):
    case = design.BY_NAME[job["case"]]
    messages = design.prefix(case, job["mode"])
    seen, events, decisions = {}, [], []
    error = None
    with Cluster(case, job["state"], unique=unique) as cluster:
        if job["mode"] == "refresh":
            fresh = cluster.lookup()
            messages[-1]["content"] += "\nCurrent lookup: " + json.dumps(fresh)
            track(seen, fresh, -1)
            events.append({"tick": -1, "action": action("lookup"), "observation": fresh})
        for tick in range(case.steps):
            if policy:
                choice = policy(case, events)
            else:
                try:
                    choice, _, _ = journal.next(messages, schema=design.SCHEMA, parser=parse)
                except PolicyResponseError as exc:
                    decisions.append(None)
                    error = str(exc)
                    break
            decisions.append(choice)
            outcome = cluster.step(choice)
            track(seen, outcome, tick)
            events.append({"tick": tick, "action": choice, "observation": outcome})
            if choice["op"] in ("finish", "escalate"):
                break
            messages.extend(
                [
                    {"role": "assistant", "content": json.dumps(choice)},
                    {
                        "role": "user",
                        "content": f"Result: {json.dumps(outcome)}. Now tick {tick + 1}. Actions left: {case.steps - tick - 1}.",
                    },
                ]
            )
        else:
            error = "step_limit"
        evidence = cluster.evidence()
    oracle.validate_prefix(case, job["state"], evidence)
    verdict = oracle.grade(evidence, seen)
    return {
        "name": job["name"],
        "messages": messages,
        "decisions": decisions,
        "events": events,
        "error": error,
        "evidence": evidence,
        "verdict": verdict,
    }
