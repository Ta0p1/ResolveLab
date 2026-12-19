"""A local refund demonstration and a CI command for Python agents."""

import argparse
import importlib
import sys
from functools import partial
from pathlib import Path

from .reporting import add_outputs, checked_paths, emit
from .testing import REFUND, evaluate
from .validation import REFUNDS, DocumentError, compile_case, invalid, warnings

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


def model_policy(case, model, options):
    from .providers import make_provider, parse_spec
    from .proxy.agent import ModelAgent
    from .proxy.cli import pairs

    if parse_spec(model)[0] in {"teacher", "hf"}:
        raise DocumentError("unsupported_model", "Use a provider supporting the HTTP action schema")
    provider, _ = make_provider(model, pairs(options, "--option"))
    agent = ModelAgent(provider, case.max_steps, redact=case.redact)

    def run(client, task):
        agent(client, task, case.api)
        if agent.error == "inference_error":
            raise DocumentError("inference_error", "Model request failed")

    return run, agent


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
        group.add_argument("--model", help="Explicit model provider for the disposable refund shop")
        sub.add_argument("--option", action="append", default=[], metavar="KEY=VALUE")
        sub.add_argument(
            "--reset",
            metavar="MODULE:FUNCTION",
            help="Reset and verify an external test service before running",
        )
        sub.add_argument("--strict", action="store_true")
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
        case = compile_case(args.scenario, strict=args.strict)
        if not args.agent and case.definition_upstream != REFUNDS:
            raise DocumentError("external_agent_required", "Supply --agent for an external sandbox")
        if args.reset and case.definition_upstream != REFUNDS:
            if load_agent(args.reset)(case.upstream) is not True:
                raise DocumentError("reset_failed", "External sandbox reset was not verified")
        driver = None
        if args.model:
            agent, driver = model_policy(case, args.model, args.option)
        else:
            if args.option:
                raise DocumentError("unused_options", "--option needs --model")
            agent = load_agent(args.agent) if args.agent else partial(refund_agent, policy=args.policy)
        try:
            verdict = evaluate(
                case, agent, seed=args.seed, log_path=args.log, sandbox_only=not args.agent
            )
        finally:
            if driver and hasattr(getattr(driver.provider, "client", None), "close"):
                driver.provider.client.close()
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
            "warnings": warnings(case),
            **({"model_error": driver.error, "steps": len(driver.decisions)} if driver else {}),
            "evidence": {
                c["rule"]: {
                    key: c[key]
                    for key in ("last_commit_seq", "reads_after", "redundant", "accepted_seqs")
                    if key in c
                }
                for c in verdict["checks"]
                if c["passed"] is False
            },
            **{
                k: verdict[k]
                for k in (
                    "definition_sha256",
                    "scenario_sha256",
                    "business_passed",
                    "missing_required",
                    "coverage",
                    "requests",
                    "false_success",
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
        result = {"name": "scenario", **invalid(exc)}
    try:
        return emit(result, output=args.output, junit=args.junit, as_json=args.json)
    except OSError as exc:
        print(f"Cannot write result: {exc.strerror}", file=sys.stderr)
        return 2
