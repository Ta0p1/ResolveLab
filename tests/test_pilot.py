import json

import httpx
import pytest

from resolvelab import pilot
from resolvelab.casedesk.runner import actions_of, run_episode


def test_opt_in_and_grant(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert pilot.main([]) == 0
    assert json.loads(capsys.readouterr().out)["episodes"] == list(pilot.IDS)
    assert len(set(pilot.IDS)) == 12
    for amounts in [
        [],
        ["--grant-cents", "1", "--budget-cents", "1"],
        ["--grant-cents", "200", "--budget-cents", "50"],
    ]:
        with pytest.raises(SystemExit):
            pilot.main(["--live", "--output", str(tmp_path / "r.json"), *amounts])


def test_metered_fixture_and_budget(tmp_path):
    spec = pilot.cases()[0]
    actions = iter(actions_of(run_episode(spec)))

    def handle(request):
        data = json.loads(request.content)
        assert request.url.host == "api.openai.com"
        assert (
            data["store"] is False
            and data["max_completion_tokens"] == pilot.OUTPUT
            and "temperature" not in data
        )
        return httpx.Response(
            200,
            json={
                "model": pilot.MODEL,
                "usage": {
                    "prompt_tokens": 800,
                    "completion_tokens": 32,
                    "completion_tokens_details": {"reasoning_tokens": 10},
                    "prompt_tokens_details": {"cached_tokens": 100},
                },
                "choices": [{"message": {"content": json.dumps(next(actions))}}],
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handle), base_url=pilot.OPTIONS["base_url"]
    ) as client:
        p = pilot.OpenAICompatibleProvider(pilot.MODEL, client=client, **pilot.OPTIONS)
        report = pilot.run(pilot.Meter(p, 1000000), [spec], tmp_path / "run.json")
        assert report["passed"] == 1 and report["complete"]
        assert report["rows"][0]["replay_verified"]
        assert report["tokens"]["input_tokens"] == 800 * report["requests"]
        assert report["bound_micro_usd"] == 4320 * report["requests"]
        assert report["rows"][0]["calls"][0]["thinking_tokens"] == 10
        low = pilot.run(pilot.Meter(p, 1), [spec], tmp_path / "budget.json")
        assert low["stop"] == "budget_stop" and low["requests"] == 0 and not low["valid"]


def test_meter_stops_on_transport_error_without_recording_response(tmp_path):
    def reject(request):
        return httpx.Response(429, json={"error": "private diagnostic"})

    with httpx.Client(
        transport=httpx.MockTransport(reject), base_url=pilot.OPTIONS["base_url"]
    ) as client:
        provider = pilot.OpenAICompatibleProvider(pilot.MODEL, client=client, **pilot.OPTIONS)
        path = tmp_path / "run.json"
        report = pilot.run(pilot.Meter(provider, 2000000), pilot.cases()[:2], path)
    assert report["stop"] == "http_429" and report["requests"] == 1
    assert not report["complete"] and report["infrastructure_errors"] == 1
    assert "private diagnostic" not in path.read_text()


def test_uncertain_usage_charges_full_reservation():
    class Bad:
        schema = {}

        def next(self, messages):
            return {}, {}, 0

    m = pilot.Meter(Bad(), 200000)
    with pytest.raises(RuntimeError):
        m.next([])
    assert m.stop and m.spent == m.calls[0]["reserved_micro_usd"] > 0
