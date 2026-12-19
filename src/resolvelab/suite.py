"""Offline validation and serial, process-isolated scenario checks."""

import argparse
import json
import math
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from .evaluation import write_report
from .reporting import CODES, add_outputs, checked_paths, write_cases
from .validation import REFUNDS, compile_case, invalid, warnings


def collect(root):
    if root.is_dir():
        return sorted(
            (
                p
                for p in root.rglob("*")
                if p.is_file() and p.suffix.lower() in {".yaml", ".yml", ".json"}
            ),
            key=lambda p: p.relative_to(root).as_posix(),
        )
    if root.suffix.lower() == ".txt":
        return [
            root.parent / line.strip()
            for line in root.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    return [root]


def problem(code):
    return {"gate": "INVALID", "reason": code, "code": code}


def plan(paths, args):
    prepared = []
    for index, path in enumerate(paths):
        row = {"name": f"file-{index + 1}", "source": path.name, "gate": "SKIPPED", "reason": "pending"}
        case = None
        try:
            case = compile_case(path, strict=args.strict)
            row.update(name=case.name, definition_sha256=case.definition_sha256, warnings=warnings(case))
        except Exception as exc:
            row.update(invalid(exc))
        prepared.append((row, case))
    names = Counter(case.name for _, case in prepared if case)
    queue = []
    for i, (row, case) in enumerate(prepared):
        if case:
            if args.case and case.name != args.case:
                continue
            if names[case.name] > 1:
                row.update(problem("duplicate_name"))
            elif args.command == "validate":
                row.update(gate="PASS", reason="valid")
            elif case.definition_upstream != REFUNDS and not (args.agent and args.reset):
                row.update(problem("external_agent_and_reset_required"))
        count = args.repeat if case else 1
        for repeat in range(count):
            key = f"{row['name']}@{args.seed}.{repeat}"
            if row["gate"] == "INVALID":
                key += f"-file{i + 1}"
            queue.append(({**row, "seed": args.seed, "repeat": repeat, "case_id": key}, case))
    if not paths or (args.case and args.case not in names):
        queue.append(
            ({"name": "collection", **problem("unknown_case" if paths else "empty_suite")}, None)
        )
    return queue


def worker(case, args, seconds):
    # Freeze the validated definition. Agent imports in another process cannot alter it.
    with tempfile.TemporaryDirectory(prefix="resolvelab-") as folder:
        path, out = Path(folder) / "input.json", Path(folder) / "result.json"
        write_report(path, {**case.data, "upstream": case.definition_upstream})
        command = [
            sys.executable,
            "-m",
            "resolvelab",
            "test",
            str(path),
            "--output",
            str(out),
            "--seed",
            str(args.seed),
        ]
        if args.strict:
            command.append("--strict")
        if args.agent:
            command.extend(["--agent", args.agent])
            if args.reset:
                command.extend(["--reset", args.reset])
        else:
            command.extend(["--policy", args.policy])
        try:
            proc = subprocess.run(
                command,
                timeout=seconds,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return problem("case_timeout")
        if not out.is_file():
            return problem("worker_exit")
        result = json.loads(out.read_text(encoding="utf-8"))
        if (
            result.pop("format", None) != "resolvelab-check/1"
            or result.get("gate") not in CODES
            or proc.returncode != CODES[result["gate"]]
        ):
            return problem("worker_result")
        if result["gate"] != "INVALID" and (
            result["name"] != case.name or result["definition_sha256"] != case.definition_sha256
        ):
            return problem("different_definition")
        result.pop("name", None)
        return result


def checkpoint(rows, args, complete=False):
    totals = Counter(row["gate"] for row in rows)
    code = max((CODES.get(r["gate"], 2) for r in rows), default=2) if complete else 2
    report = {
        "format": "resolvelab-suite/1",
        "command": args.command,
        "complete": complete,
        "gate": ("PASS", "FAIL", "INVALID")[code],
        "collected": len(rows),
        "passed": totals["PASS"],
        "failed": totals["FAIL"],
        "invalid": totals["INVALID"],
        "skipped": totals["SKIPPED"],
        "cases": rows,
    }
    if args.output:
        write_report(args.output, report)
    if args.junit:
        write_cases(args.junit, rows)
    return code, report


def execute(queue, args, deadline):
    rows = [row for row, _ in queue]
    checkpoint(rows, args)
    try:
        for row, case in queue:
            if row["gate"] != "SKIPPED":
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                row.update(problem("suite_timeout"))
                break
            try:
                result = worker(case, args, min(remaining, args.timeout))
                if result.get("code") == "case_timeout" and remaining <= args.timeout:
                    result = problem("suite_timeout")
                row.update(result)
            except Exception as exc:
                row.update(invalid(exc))
            checkpoint(rows, args)
            if row.get("code") == "suite_timeout":
                break
    except KeyboardInterrupt:
        row.update(problem("interrupted"))
    for row in rows:
        if row["gate"] == "SKIPPED":
            row["reason"] = "aborted"
    return checkpoint(
        rows, args, complete=not any(r.get("code") in {"suite_timeout", "interrupted"} for r in rows)
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resolvelab")
    group = parser.add_subparsers(dest="command", required=True)
    for cmd in ("validate", "suite"):
        sub = group.add_parser(cmd)
        sub.add_argument(
            "root", type=Path, help="Directory, scenario, or .txt file with one relative path per line"
        )
        sub.add_argument("--strict", action="store_true")
        sub.add_argument("--case", help="Run only this scenario name")
        sub.set_defaults(seed=0, repeat=1, suite_timeout=600)
        add_outputs(sub)
    sub = group.choices["suite"]
    choice = sub.add_mutually_exclusive_group()
    choice.add_argument("--agent", metavar="MODULE:FUNCTION")
    choice.add_argument(
        "--policy", choices=("verify", "same-key", "new-key", "unverified"), default="verify"
    )
    sub.add_argument("--reset", metavar="MODULE:FUNCTION")
    sub.add_argument("--seed", type=int, default=0)
    sub.add_argument("--repeat", type=int, default=1)
    sub.add_argument("--timeout", type=float, default=60, help="Seconds per worker, including startup")
    sub.add_argument("--suite-timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= 10000 or any(
        not math.isfinite(t) or t <= 0 for t in (args.suite_timeout, getattr(args, "timeout", 60))
    ):
        parser.error("Use positive finite timeouts and 1..10000 repeats")
    deadline = time.monotonic() + args.suite_timeout
    checked_paths(parser, args.root, args.output, args.junit)
    try:
        paths = collect(args.root)
        outputs = {p.resolve() for p in (args.output, args.junit) if p}
        if any(p.resolve() in outputs for p in paths) or (
            args.root.is_dir()
            and any(
                p.is_relative_to(args.root.resolve()) and p.suffix.lower() in {".json", ".yaml", ".yml"}
                for p in outputs
            )
        ):
            parser.error("Write reports outside the scenario collection")
        queue = plan(paths, args)
    except (OSError, UnicodeError):
        queue = [({"name": "collection", **problem("unreadable_collection")}, None)]
    code, report = execute(queue, args, deadline)
    if args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        for row in report["cases"]:
            print(
                row["gate"],
                row.get("case_id", row["name"]),
                row.get("source", ""),
                row["reason"],
                *row.get("failed_rules", []),
                *row.get("missing_required", []),
            )
            for message in row.get("warnings", []):
                print("  Warning:", message)
            if row["gate"] == "FAIL":
                print("  Re-run this suite with --case", row["name"], "--seed", args.seed, "--repeat 1")
        print(report["gate"], report["collected"], "collected")
    return code
