"""Compact CI output. Never include prompts, response bodies or model arguments."""

import json
import os
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .evaluation import write_report

CODES = {"PASS": 0, "FAIL": 1, "INVALID": 2}


def write_junit(path, result):
    write_cases(path, [result])


def write_cases(path, rows):
    suite = ET.Element(
        "testsuite",
        name="ResolveLab",
        tests=str(len(rows)),
        failures=str(sum(r["gate"] == "FAIL" for r in rows)),
        errors=str(sum(r["gate"] == "INVALID" for r in rows)),
        skipped=str(sum(r["gate"] == "SKIPPED" for r in rows)),
    )
    for row in rows:
        case = ET.SubElement(
            suite, "testcase", classname="resolvelab", name=row.get("case_id", row["name"])
        )
        if row["gate"] != "PASS":
            tag = {"INVALID": "error", "FAIL": "failure", "SKIPPED": "skipped"}[row["gate"]]
            details = [row["reason"], *row.get("failed_rules", []), *row.get("missing_required", [])]
            ET.SubElement(case, tag, message=", ".join(details))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        ET.ElementTree(suite).write(tmp, encoding="utf-8", xml_declaration=True)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def emit(result, *, output=None, junit=None, as_json=False):
    result = {"format": "resolvelab-check/1", **result}
    if output:
        write_report(Path(output), result)
    if junit:
        write_junit(junit, result)
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        print(f"{result['gate']}  {result['name']}  {result['reason']}")
        for rule in result.get("coverage", []):
            print(f"  {rule['id']} injected at {rule['injected']} (required={rule['required']})")
        for key in ("accepted_writes", "distinct_operations", "refunds_committed", "refunded_total"):
            if key in result:
                print(f"  {key:22} {result[key]}")
    return CODES[result["gate"]]


def checked_paths(parser, *paths):
    resolved = [Path(p).resolve() for p in paths if p is not None]
    if len(set(resolved)) != len(resolved):
        parser.error("Input, report, JUnit and log paths must be distinct")


def add_outputs(parser):
    parser.add_argument("--output", type=Path, help="Compact JSON report")
    parser.add_argument("--junit", type=Path, help="JUnit XML report")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of a human summary")
