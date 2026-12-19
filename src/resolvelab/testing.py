"""Public testing helpers. Each sandbox scenario owns a fresh, disposable service."""

from contextlib import contextmanager
from pathlib import Path

from .proxy import Scenario, run_episode
from .refunds import ShopServer
from .validation import REFUNDS, compile_case

REFUND = Path(__file__).with_name("fixtures") / "refund.yaml"


@contextmanager
def resolve(scenario, *, sandbox_only=False, strict=False):
    case = compile_case(scenario, strict=strict)
    if case.definition_upstream == REFUNDS:
        with ShopServer() as server:
            active = Scenario({**case.data, "upstream": server.url})
            active.definition_upstream = REFUNDS
            yield active, server.shop
    else:
        if sandbox_only:
            raise ValueError("Supply --agent for an external sandbox")
        yield case, None


def evaluate(scenario, agent, *, seed=0, log_path=None, sandbox_only=False, strict=False):
    """Run an agent(client, task) against a YAML path or a validated Scenario."""
    with resolve(scenario, sandbox_only=sandbox_only, strict=strict) as (active, shop):
        episode = run_episode(active, agent, seed=seed, log_path=log_path)
        verdict = episode.verdict()
        if shop is not None:
            verdict["confirmed_commits"] = verdict["refunds_committed"] = len(shop.refunds)
            verdict["refunded_total"] = sum(r["amount"] for r in shop.refunds)
        return verdict


def assert_scenario(scenario, agent, **kwargs):
    """Raise an assertion for agent failures. Invalid runs propagate separately."""
    verdict = evaluate(scenario, agent, **kwargs)
    if not verdict["passed"]:
        failed = ", ".join(c["rule"] for c in verdict["checks"] if c["passed"] is False)
        raise AssertionError(f"{verdict['scenario']}: {verdict['failure_category']} ({failed})")
    return verdict
