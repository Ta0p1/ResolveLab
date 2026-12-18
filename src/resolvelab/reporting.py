"""Compact CI output. Never include prompts, response bodies or model arguments."""

import json
import os
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .evaluation import write_report

CODES = {"PASS": 0, "FAIL": 1, "INVALID": 2}


def write_junit(path, result):
    gate = result["gate"]
    suite = ET.Element(
        "testsuite",
        name="ResolveLab",
        tests="1",
        failures=str(int(gate == "FAIL")),
        errors=str(int(gate == "INVALID")),
    )
    case = ET.SubElement(suite, "testcase", classname="resolvelab", name=result["name"])
    if gate != "PASS":
        ET.SubElement(case, "error" if gate == "INVALID" else "failure", message=result["reason"])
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
