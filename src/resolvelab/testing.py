"""Public testing helpers. Each sandbox scenario owns a fresh, disposable service."""

from contextlib import contextmanager
from pathlib import Path

from .proxy import Scenario, run_episode
from .proxy.scenario import read_scenario
from .refunds import ShopServer

REFUND = Path(__file__).with_name("fixtures") / "refund.yaml"


@contextmanager
def resolve(scenario, *, sandbox_only=False):
    data = scenario.data if isinstance(scenario, Scenario) else read_scenario(scenario)
    if data.get("upstream") == "sandbox://refunds":
        with ShopServer() as server:
            yield Scenario({**data, "upstream": server.url}), server.shop
    else:
        if sandbox_only:
            raise ValueError("Supply --agent for an external sandbox")
        yield Scenario(data), None


def evaluate(scenario, agent, *, seed=0, log_path=None, sandbox_only=False):
    """Run an agent(client, task) against a YAML path or a validated Scenario."""
    with resolve(scenario, sandbox_only=sandbox_only) as (active, shop):
        episode = run_episode(active, agent, seed=seed, log_path=log_path)
        verdict = episode.verdict()
        if shop is not None:
            verdict["refunds_committed"] = len(shop.refunds)
            verdict["refunded_total"] = sum(r["amount"] for r in shop.refunds)
        return verdict


def assert_scenario(scenario, agent, **kwargs):
    """Raise an assertion for agent failures. Invalid runs propagate separately."""
    verdict = evaluate(scenario, agent, **kwargs)
    if not verdict["passed"]:
        failed = ", ".join(c["rule"] for c in verdict["checks"] if c["passed"] is False)
        raise AssertionError(f"{verdict['scenario']}: {verdict['failure_category']} ({failed})")
    return verdict
