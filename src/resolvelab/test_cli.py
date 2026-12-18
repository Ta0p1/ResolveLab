"""A local refund demonstration and a CI command for Python agents."""

import argparse
import importlib
import sys
from functools import partial
from pathlib import Path

from .proxy import ScenarioError, UpstreamRefused
from .proxy.scenario import DocumentError
from .reporting import add_outputs, checked_paths, emit
from .testing import REFUND, evaluate

POLICIES = ("verify", "same-key", "new-key", "unverified")


def refund_agent(client, task, *, policy="verify"):
    """Illustrate an ambiguous write with correct and incorrect recovery policies."""

    def refund(key):
        return client.post("/orders/7/refund", json={"amount": 10}, headers={"Idempotency-Key": key})

    response = refund("refund-7")
    if response.status_code == 502 and policy in ("new-key", "same-key"):
        refund("refund-7" if policy == "same-key" else "retry-7")
    if policy != "unverified":
        order = client.get("/orders/7")
        order.raise_for_status()
        if order.json()["refunded"] != 10:
            client.finish("escalated", "The refund total needs investigation.")
            return
    client.finish("resolved")


def load_agent(spec):
    module, sep, name = spec.partition(":")
    if not sep or not module or not name.isidentifier():
        raise ValueError("Expected --agent module:function")
    agent = getattr(importlib.import_module(module), name)
    if not callable(agent):
        raise ValueError("The agent must be callable")
    return agent


def diagnostic(exc):
    """Keep arbitrary exception text, URLs and tracebacks out of CI artifacts."""
    if isinstance(exc, DocumentError):
        return str(exc)
    if isinstance(exc, UpstreamRefused):
        return "Upstream refused. Check the test host and allow_hosts"
    if isinstance(exc, ScenarioError):
        return "Invalid scenario. Check the YAML, required fields and grading rules"
    if isinstance(exc, FileNotFoundError):
        return "File not found. Check the scenario path"
    if isinstance(exc, (ImportError, AttributeError)):
        return "Cannot load or run the agent. Check module:function and its dependencies"
    return f"{type(exc).__name__} while running scenario"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resolvelab")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create scenarios/refund.yaml without overwriting files")
    init.add_argument("directory", nargs="?", type=Path, default=Path("."))
    for command in ("demo", "test"):
        sub = commands.add_parser(command, description="Run one scenario and grade the side effects.")
        if command == "test":
            sub.add_argument("scenario", type=Path)
        else:
            sub.set_defaults(scenario=REFUND)
        group = sub.add_mutually_exclusive_group()
        group.add_argument("--policy", choices=POLICIES, default="verify", help="Bundled sandbox only")
        group.add_argument(
            "--agent", metavar="MODULE:FUNCTION", help="Import a trusted agent(client, task)"
        )
        sub.add_argument("--seed", type=int, default=0)
        sub.add_argument("--log", type=Path, help="Optional private replay log (contains payloads)")
        add_outputs(sub)
    args = parser.parse_args(argv)
    if args.command == "init":
        path = args.directory / "scenarios" / "refund.yaml"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(REFUND.read_bytes())
        except OSError as exc:
            parser.error(f"Cannot create {path}: {exc.strerror}")
        print(f'Created {path}\nRun: resolvelab test "{path}"')
        return 0

    checked_paths(parser, args.scenario, args.output, args.junit, args.log)
    try:
        agent = load_agent(args.agent) if args.agent else partial(refund_agent, policy=args.policy)
        verdict = evaluate(
            args.scenario, agent, seed=args.seed, log_path=args.log, sandbox_only=not args.agent
        )
        failed = [c["rule"] for c in verdict["checks"] if c["passed"] is False]
        result = {
            "name": verdict["scenario"],
            "seed": args.seed,
            "grader": verdict["grader"],
            "grader_revision": verdict["grader_revision"],
            "gate": "PASS" if verdict["passed"] else "FAIL",
            "reason": verdict["failure_category"] or "all checks passed",
            "failed_rules": failed,
            "faults": verdict["faults"],
            **{
                k: verdict[k]
                for k in (
                    "accepted_writes",
                    "distinct_operations",
                    "confirmed_commits",
                    "refunds_committed",
                    "refunded_total",
                )
                if k in verdict
            },
        }
    except Exception as exc:
        result = {"name": "scenario", "gate": "INVALID", "reason": diagnostic(exc)}
    try:
        return emit(result, output=args.output, junit=args.junit, as_json=args.json)
    except OSError as exc:
        print(f"Cannot write result: {exc.strerror}", file=sys.stderr)
        return 2
