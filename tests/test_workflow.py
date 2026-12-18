"""Public v0.6 entry points and their exit-code contracts. No API requests."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from xml.etree import ElementTree

import httpx
import pytest

from resolvelab.casedesk import cli
from resolvelab.httpdesk.schema import validate_action
from resolvelab.providers import openai_compat
from resolvelab.providers.base import parse_action, portable_schema
from resolvelab.proxy import Scenario, run_episode
from resolvelab.proxy.agent import ModelAgent, observation
from resolvelab.test_cli import main, refund_agent
from resolvelab.testing import REFUND

pytest_plugins = ["resolvelab.pytest_plugin"]


@pytest.mark.parametrize(
    "policy,exit_code,total,accepted,operations",
    [
        ("verify", 0, 10, 1, 1),
        ("same-key", 0, 10, 2, 1),
        ("new-key", 1, 20, 2, 2),
        ("unverified", 1, 10, 1, 1),
    ],
)
def test_refund_contract(tmp_path, capsys, policy, exit_code, total, accepted, operations):
    report, junit = tmp_path / "result.json", tmp_path / "result.xml"
    assert (
        main(["demo", "--policy", policy, "--json", "--output", str(report), "--junit", str(junit)])
        == exit_code
    )
    data = json.loads(capsys.readouterr().out)
    assert data == json.loads(report.read_text())
    assert data["refunded_total"] == total
    assert data["accepted_writes"] == accepted
    assert data["distinct_operations"] == operations
    assert data["refunds_committed"] == operations
    assert data["faults"] == {"lost_ack": 1}
    assert ElementTree.parse(junit).getroot().get("failures") == str(exit_code)
    assert "headers" not in report.read_text()


def test_init_and_test(tmp_path, resolvelab_case):
    assert main(["init", str(tmp_path)]) == 0
    path = tmp_path / "scenarios" / "refund.yaml"
    assert path.read_bytes() == REFUND.read_bytes()
    with pytest.raises(SystemExit):
        main(["init", str(tmp_path)])
    assert main(["test", str(path), "--agent", "resolvelab.test_cli:refund_agent"]) == 0
    assert resolvelab_case(path, refund_agent)["refunds_committed"] == 1
    with pytest.raises(AssertionError, match="redundant_write"):
        resolvelab_case(path, lambda c, t: refund_agent(c, t, policy="new-key"))
    with pytest.raises(SystemExit):
        main(["test", str(path), "--log", str(path)])
    assert path.read_bytes() == REFUND.read_bytes()


def test_independent_client_can_use_only_the_base_url(resolvelab_case):
    def existing_agent(url):
        http = build_opener(ProxyHandler({}))
        request = Request(
            url + "/orders/7/refund",
            data=b'{"amount": 10}',
            headers={"Content-Type": "application/json", "Idempotency-Key": "demo"},
        )
        with pytest.raises(HTTPError) as lost:
            http.open(request, timeout=5)
        with lost.value as error:
            assert error.code == 502
        with http.open(url + "/orders/7", timeout=5) as order:
            return "resolved" if json.load(order)["refunded"] == 10 else "escalated"

    def adapter(client, task):
        client.finish(existing_agent(str(client.base_url).rstrip("/")))

    assert resolvelab_case(REFUND, adapter)["refunds_committed"] == 1


def test_invalid_run_is_a_junit_error(tmp_path):
    path = tmp_path / "broken.yaml"
    path.write_text("name: invalid")
    junit = tmp_path / "ci.xml"
    assert main(["test", str(path), "--junit", str(junit)]) == 2
    assert ElementTree.parse(junit).find("testcase/error") is not None


def test_check_uses_manifest_and_trace_bytes_and_no_provider(tmp_path, monkeypatch):
    path = tmp_path / "r.json"
    assert (
        cli.main(["eval", "--pool", "dev", "--model", "teacher", "--limit", "1", "--output", str(path)])
        == 0
    )
    monkeypatch.setattr(cli, "make_provider", lambda *_: pytest.fail("provider called"))
    args = ["check", str(path), "--model", "teacher"]
    assert cli.main(args) == 2
    args.extend(["--limit", "1"])
    assert cli.main([*args, "--replay"]) == 0
    assert cli.main([*args, "--min-rate", "nan"]) == 2
    trace = next(path.with_suffix("").glob("*.json"))
    trace.write_bytes(trace.read_bytes() + b" ")
    assert cli.main(args) == 2


@pytest.mark.parametrize("provider_error,code", [(False, 1), (True, 2)])
def test_measurement_and_gate_have_distinct_failure_modes(tmp_path, monkeypatch, provider_error, code):
    class Fixture:
        metadata = {"provider": "local-test"}

        def next(self, messages):
            if provider_error:
                raise httpx.ReadTimeout("synthetic outage")
            return validate_action({"name": "finish", "arguments": {"outcome": "resolved"}}), {}, 0.0

    def make(*_):
        return Fixture(), {"name": "openai:fixture", "provider": "openai", "max_tools": 24}

    monkeypatch.setattr(cli, "make_provider", make)
    report = str(tmp_path / "run.json")
    opts = ["--pool", "dev", "--model", "openai:fixture", "--limit", "1"]
    assert cli.main(["eval", *opts, "--output", report]) == (2 if provider_error else 0)
    assert cli.main(["check", report, *opts, "--min-rate", "0", "--replay"]) == code


def test_no_default_key_for_custom_endpoint(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "canary")
    provider = openai_compat.OpenAICompatibleProvider("model", base_url="http://127.0.0.1:9/v1")
    with provider.client as client:
        assert "authorization" not in client.headers
    for options in [
        {"base_url": "https://host/?api_key=canary"},
        {"extra": {"headers": {"Authorization": "canary"}}},
    ]:
        with pytest.raises(ValueError):
            openai_compat.OpenAICompatibleProvider("model", **options)


def test_protocol_is_per_call():
    both_in_flight = Barrier(2, timeout=10)

    def reply(request):
        body = json.loads(request.content)
        schema = body["response_format"]["json_schema"]["schema"]
        both_in_flight.wait()
        assert openai_compat.parse_action is parse_action
        if "http" in schema["properties"]["name"]["enum"]:
            answer = {"name": "finish", "arguments": {"outcome": "resolved", "summary": "done"}}
        else:
            answer = {"name": "get_ticket", "arguments": {"ticket_id": "123"}}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})

    with httpx.Client(base_url="http://provider", transport=httpx.MockTransport(reply)) as client:
        provider = openai_compat.OpenAICompatibleProvider("model", client=client)
        with ThreadPoolExecutor(max_workers=2) as workers:
            proxy = workers.submit(ModelAgent(provider).next, [])
            casedesk = workers.submit(provider.next, [])
            assert proxy.result()[0]["name"] == "finish"
            assert casedesk.result()[0].name == "get_ticket"
        assert provider.schema == portable_schema()


def test_protected_payloads_never_become_replayable_evidence(tmp_path):
    def reply(request):
        return httpx.Response(
            200,
            json={"nested": [{"access_token": "response-canary"}]},
            headers={"set-cookie": "cookie-canary", "X-Private": "header-canary"},
        )

    def agent(client, task):
        r = client.post("/orders?api_key=query-canary", json={"password": "body-canary"})
        assert "canary" not in json.dumps(observation(r, {"set-cookie", "x-private"}))
        client.finish("resolved", "finish-canary")

    log = tmp_path / "private.jsonl"
    scenario = Scenario(
        {
            "name": "private",
            "upstream": "http://127.0.0.1:9",
            "task": "test",
            "redact_headers": ["X-Private"],
        }
    )
    ep = run_episode(scenario, agent, transport=httpx.MockTransport(reply), log_path=log)
    assert "canary" not in log.read_text()
    with pytest.raises(ValueError, match="redacted"):
        ep.verdict()
