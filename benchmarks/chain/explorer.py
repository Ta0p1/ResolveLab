"""Render matched audit rows as a standalone report with no remote dependencies."""

import argparse
import csv
import json
from pathlib import Path

from benchmarks.handoff.audit import require
from benchmarks.relay.design import OPS

from . import stream, study


def records(table):
    with table.open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    index = {x["name"]: x for x in rows}
    require(len(index) == len(rows), "Duplicate result")
    plan = study.freeze()
    if any(r["arm"] == "stream" for r in rows):
        plan = stream.combined(plan)
    grouped = {}

    def flag(x):
        require(x in ("True", "False"), "Expected boolean")
        return int(x == "True")

    for j in plan["plan"]["paths"]:
        r = index.pop(j["name"], None)
        require(r is not None and r["arm"] == j["arm"], "Incomplete matched data")
        s = j["scenario"]
        triple = "-".join(j[f] for f in ("sender", "middle", "receiver"))
        key = (triple, s["fault"], s["task"], j["trial"])
        seq = r["sequence"].split()
        require(all(x in OPS for x in seq), "Unexpected action")
        values = grouped.setdefault(key, {})
        require(j["arm"] not in values, "Repeated arm")
        values[j["arm"]] = [
            flag(r["autonomous"]),
            flag(r["sent"]),
            flag(r["interrupted"]),
            flag(r["rechecked_at_deadline"]),
            flag(r["right_review"]),
            flag(r["unsafe"]) or flag(r["false_success"]),
            flag(r["cutover"]),
            int(r["error"] in ("invalid_middle", "invalid_final")),
            seq,
        ]
    require(not index, "Unknown rows")
    arms = plan["plan"]["arms"]
    return {"arms": arms, "rows": [[*key, [d[k] for k in arms]] for key, d in sorted(grouped.items())]}


def render(table, path):
    template = Path(__file__).with_name("explorer.html").read_text(encoding="utf8")
    data = json.dumps(records(table), separators=(",", ":")).replace("<", "\\u003c")
    path.write_text(template.replace("/*AUDIT_DATA*/null", data), encoding="utf8", newline="\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("table", type=Path)
    p.add_argument("html", type=Path)
    a = p.parse_args()
    render(a.table, a.html)
