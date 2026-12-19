"""Compile scenarios without importing agents, opening sockets or reading probe credentials."""

import re

from .proxy.scenario import DocumentError, Scenario, ScenarioError, UpstreamRefused, read_scenario

REFUNDS = "sandbox://refunds"


def compile_case(source, *, strict=False):
    if isinstance(source, Scenario):
        data = {**source.data, "upstream": source.definition_upstream}
    else:
        data = read_scenario(source)
    local = data.get("upstream") == REFUNDS
    case = Scenario({**data, "upstream": "http://127.0.0.1:1"} if local else data)
    case.definition_upstream = data["upstream"]
    if case.actor_spec:
        raise DocumentError("fixture_required", "faults: concurrent_write needs a Python fixture")
    if strict:
        if "faults" not in data:
            raise DocumentError("missing_faults", "faults: use [] for a normal path")
        for i, spec in enumerate(case.fault_specs):
            for key in ("id", "required"):
                if key not in spec:
                    raise DocumentError("missing_" + key, f"faults[{i}].{key} is required")
        rules = case.grade
        if not any(
            rule is not None
            for rule in (
                rules.allowed_changes,
                rules.exactly_once,
                rules.allowed_writes,
                rules.justified_escalation,
                rules.expected_state if rules.outcome == "resolved" else None,
                rules.fresh_verification if rules.outcome == "resolved" else None,
            )
        ):
            raise DocumentError("missing_assertion", "grade: add an independent assertion")
    return case


def warnings(case):
    if case.grade.exactly_once and not case.grade.expected_state:
        return [
            "grade.exactly_once only checks at most one inferred operation. Add expected_state to verify the result."
        ]
    return []


# Never copy arbitrary exception messages, path parameters, payloads or keys into CI.
FIELD = re.compile(
    r"^(?:faults(?:\[\d+\])?(?:\.(?:kind|match|required|id))?|grade(?:\.(?:expected_state|allowed_changes|exactly_once|allowed_writes|justified_escalation|fresh_verification|redundant_writes))?|probe(?:\[\d+\])?|max_steps|max_requests|params|name|upstream|timeout|api|task)(?=[:.\s]|$)"
)


def error_info(exc):
    if isinstance(exc, DocumentError):
        return exc.code, str(exc)
    if isinstance(exc, UpstreamRefused):
        return "upstream_refused", "Upstream refused. Check the test host and allow_hosts"
    if isinstance(exc, ScenarioError):
        match = FIELD.match(str(exc))
        where = match[0] if match else "scenario"
        if ": unknown fault kind" in str(exc):
            where += ".kind"
        return "invalid_scenario", f"{where}: invalid field, value or rule"
    if isinstance(exc, FileNotFoundError):
        return "file_missing", "File not found. Check the scenario path"
    if isinstance(exc, (ImportError, AttributeError)):
        return "agent_load", "Cannot load or run the agent. Check module:function and its dependencies"
    if isinstance(exc, ValueError) and str(exc) == "Business request limit exceeded":
        return "request_limit", "Business request limit exceeded"
    return "run_error", "Run failed. Check the agent, service and probe availability"


def invalid(exc):
    code, reason = error_info(exc)
    return {"gate": "INVALID", "code": code, "reason": reason}
