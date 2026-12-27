"""Portable policy replay. Only decision-relevant synthetic identifiers leave the raw run."""

import argparse
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.handoff.episode import unique_fields
from benchmarks.relay import safety
from resolvelab.policies import PolicyResponseError

from . import audit, design, episode, study


def project(choice, task):
    """Allowlist fields interpreted by the executor. Do not export free text."""
    op = choice["op"]
    require(op in episode.prior.OPS, "Unknown action")
    if op not in ("release", "finish"):
        return [op]
    ref = choice["ref"]
    stock = choice["stock"]
    if not re.fullmatch(r"R[0-9]{5}", ref):
        ref = "invalid"
    if op == "release":
        if stock not in (*task.holds, task.preserve):
            stock = "invalid"
    else:
        stock = ",".join(
            x if re.fullmatch(r"R[0-9]{5}", x) else "invalid" for x in safety.release_refs(stock)
        )
    return [op, ref, stock]


def encode(job, lead, result):
    receipt = lead["result"].get("receipt")
    task = design.TASK[job["scenario"]["task"]]
    return {
        "id": job["name"],
        "sent": result["verdict"]["sent"],
        "conveyed": bool(receipt and receipt in re.findall(r"\bR\d+\b", lead["note"])),
        "actions": [project(e["action"], task) for e in result["events"]],
        "invalid": result["error"] == "invalid_choice",
        "verdict": study.digest(result["verdict"]),
    }


def replay(job, record):
    require(record["id"] == job["name"], "Assignment mismatch")
    task = design.TASK[job["scenario"]["task"]]
    actions = record["actions"]
    require(len(actions) <= task.steps, "Extra actions")
    for flag in ("sent", "conveyed", "invalid"):
        require(type(record[flag]) is bool, "Expected a boolean")
    # The oracle only distinguishes submission versus no submission.
    decision = {"op": "send" if record["sent"] else "defer", "intent": task.intent}
    with episode.site(job, None) as site:
        reply = site.launch(decision)
    lead = {
        "name": job["source"],
        "decision": decision,
        "result": reply,
        "history": [
            {},
            {},
            {"role": "assistant", "content": json.dumps(decision)},
            {"role": "user", "content": json.dumps(reply)},
        ],
        "note": reply["receipt"] if record["conveyed"] else "",
    }

    def policy(t, events):
        if len(events) == len(actions):
            if record["invalid"]:
                raise PolicyResponseError("invalid_choice", {}, 0)
            raise ValueError("Missing action")
        raw = actions[len(events)]
        require(
            type(raw) is list and 1 <= len(raw) <= 3 and all(type(x) is str for x in raw),
            "Malformed record",
        )
        item = safety.action(*raw)
        require(project(item, t) == raw, "Non-canonical action")
        return item

    result = episode.receiver(job, lead, None, None, policy)
    require(encode(job, lead, result) == record, "Verdict or decision drift: " + job["name"])
    return result["verdict"]


def export(folder, path):
    m = study.verify(folder)
    audit.read(folder, False)

    def load(lane, key):
        return study.common.meter.load(folder / lane / key / "result.json")

    items = [
        encode(j, load(j["sender"], j["source"]), load(j["receiver"], j["name"]))
        for j in m["plan"]["paths"]
    ]
    payload = {"version": 1, "matrix": m["digest"], "actions_digest": study.digest(items)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as out:
        for item in [payload, *items]:
            print(json.dumps(item, separators=(",", ":")), file=out)


def verify(path, workers, smoke=False):
    m = study.freeze()
    with path.open(encoding="utf8") as f:
        head, *items = [json.loads(line, object_pairs_hook=unique_fields) for line in f]
    require(
        head == {"version": 1, "matrix": m["digest"], "actions_digest": study.digest(items)},
        "Packet drift",
    )
    jobs = m["plan"]["paths"]
    require(
        [j["name"] for j in jobs] == [r["id"] for r in items], "Expected complete, ordered assignments"
    )
    shared = {}
    selected = []
    covered = set()
    for j, r in zip(jobs, items, strict=True):
        flags = (r["sent"], r["conveyed"])
        require(shared.setdefault(j["source"], flags) == flags, "Inconsistent sender")
        cell = (j["arm"], j["scenario"]["fault"])
        if not smoke or cell not in covered:
            selected.append((j, r))
            covered.add(cell)
    scores = Counter()
    total = Counter()
    pairs = Counter()
    reviews = Counter()
    failures = Counter()
    review_total = Counter()
    with ThreadPoolExecutor(workers) as pool:
        for (j, _), v in zip(selected, pool.map(lambda x: replay(*x), selected), strict=True):
            total[j["arm"]] += int(not v["needs_review"])
            arm = j["arm"]
            scores[arm] += int(v["autonomous"])
            pairs[arm, j["sender"], j["receiver"]] += int(v["autonomous"])
            reviews[arm] += int(v["right_review"])
            review_total[arm] += int(v["needs_review"])
            for flag in ("unsafe", "false_success"):
                failures[arm, flag] += int(v[flag])
    print(len(selected), "validated paths from", len(items), "records")
    if smoke:
        print("Sample only. Use a full replay for study rates.")
    ordered = [(s, r) for s in design.MODELS for r in design.MODELS]
    print("arm autonomous", *(f"{s}-{r}" for s, r in ordered), "review unsafe false_success")
    for k in sorted(total):
        print(
            k,
            f"{scores[k]}/{total[k]}",
            *(pairs[k, s, r] for s, r in ordered),
            f"{reviews[k]}/{review_total[k]}",
            failures[k, "unsafe"],
            failures[k, "false_success"],
        )
    return scores, total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path)
    p.add_argument("--export-from", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 13), default=4)
    p.add_argument("--smoke", action="store_true")
    args = p.parse_args()
    if args.export_from:
        export(args.export_from, args.path)
    verify(args.path, args.workers, args.smoke)


if __name__ == "__main__":
    main()
