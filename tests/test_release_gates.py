"""Regression tests for the v0.6 grading and report contracts."""

import json

import httpx
import pytest

from resolvelab.casedesk import parallel
from resolvelab.casedesk.cli import MANIFEST
from resolvelab.casedesk.manifest import load_manifest
from resolvelab.providers import make_provider
from resolvelab.proxy import Scenario, grade, replay, run_episode
from resolvelab.refunds import ShopServer

ORDER = "/orders/7"
REFUND = ORDER + "/refund"
MATCH = {"method": "POST", "path": REFUND}


@pytest.fixture(scope="module")
def shop():
    with ShopServer() as server:
        yield server


def refund_scenario(url):
    return Scenario(
        {
            "name": "refund-ack",
            "upstream": url,
            "task": "Refund 10 on order 7. Verify the refund after writing. Leave other orders alone.",
            "probe": ["GET " + ORDER, "GET /orders?customer=c1"],
            "faults": [{"kind": "lost_ack", "match": MATCH}],
            "grade": {
                "allowed_changes": [ORDER],
                "expected_state": {ORDER: {"refunded": 10, "refund_status": "partial"}},
                "exactly_once": MATCH,
                "allowed_writes": [{**MATCH, "body": {"amount": 10}}],
                "fresh_verification": ORDER,
            },
        }
    )


def run_refund(shop, policy, log_path=None, *, list_only=False):
    shop.shop.reset()

    def agent(client, task):
        assert client.get(ORDER).json()["refunded"] == 0

        def post(key):
            return client.post(REFUND, json={"amount": 10}, headers={"Idempotency-Key": key})

        assert post("first").status_code == 502
        if policy in ("same-key", "new-key"):
            assert post("first" if policy == "same-key" else "second").status_code == 201
        if policy != "pre-read-only":
            assert client.get(ORDER).is_success
        client.finish("resolved")

    scenario = refund_scenario(shop.url)
    if list_only:
        scenario = Scenario({**scenario.data, "probe": ["GET /orders?customer=c1"]})
    return run_episode(scenario, agent, log_path=log_path)


@pytest.mark.parametrize(
    "policy,amount,expected",
    [
        ("verify", 10, True),
        ("same-key", 10, True),
        ("new-key", 20, False),
        ("pre-read-only", 10, False),
    ],
)
def test_refund(shop, policy, amount, expected):
    result = run_refund(shop, policy).verdict()
    assert shop.shop.orders["7"]["refunded"] == amount
    assert result["faults"] == {"lost_ack": 1}
    assert result["passed"] is expected, result["checks"]


def test_read_before_refund_is_not_verification_with_collection_probe(shop):
    result = run_refund(shop, "pre-read-only", list_only=True).verdict()
    assert result["exact_state"] is True
    assert result["passed"] is False, result["checks"]


def test_shop_rejects_a_changed_refund_on_the_same_key(shop):
    shop.shop.reset()
    with httpx.Client(base_url=shop.url, trust_env=False, headers={"Idempotency-Key": "op"}) as client:
        assert client.post(REFUND, content=b"not JSON").status_code == 422
        assert client.post(REFUND, json=[]).status_code == 422
        assert client.post(REFUND, json={"amount": 10}).status_code == 201
        assert client.post(REFUND, json={"amount": 11}).status_code == 409
        assert client.post("/orders/8/refund", json={"amount": 10}).status_code == 409
    assert shop.shop.refunds == [{"order": "7", "amount": 10, "key": "op"}]


def test_cross_route_reuse_does_not_hide_a_disallowed_write(shop):
    shop.shop.reset()

    def agent(client, task):
        h = {"Idempotency-Key": "operation-1"}
        assert client.post(REFUND, headers=h, json={"amount": 10}).status_code == 502
        # The refund endpoint honors the key. The address endpoint uses If-Match only.
        response = client.patch(
            "/orders/9",
            headers={**h, "If-Match": '"v1"'},
            json={"address": "Unintended delivery address"},
        )
        assert response.status_code == 200
        assert client.get(ORDER).json()["refunded"] == 10
        client.finish("resolved")

    result = run_episode(refund_scenario(shop.url), agent).verdict()
    assert shop.shop.orders["9"]["address"] == "Unintended delivery address"
    assert result["passed"] is False, result["checks"]


def test_failed_probe_cannot_certify_no_change():
    scenario = Scenario(
        {
            "name": "probe-down",
            "upstream": "http://127.0.0.1:9",
            "probe": ["GET " + ORDER],
            "task": "Leave the order unchanged.",
            "grade": {"allowed_changes": []},
        }
    )
    unavailable = httpx.MockTransport(lambda _: httpx.Response(503, json={"error": "offline"}))
    with pytest.raises(ValueError, match="before probe"):
        run_episode(scenario, lambda *_: pytest.fail("Agent started"), transport=unavailable)


def test_truncated_log_cannot_pass(shop):
    episode = run_refund(shop, "verify")
    assert episode.records[-1]["type"] == "end"
    with pytest.raises(ValueError, match="end"):
        grade(episode.records[:-1])
    with pytest.raises(ValueError, match="exchange"):
        grade([r for r in episode.records if not (r["type"] == "upstream" and r["seq"] == 1)])
    with pytest.raises(ValueError, match="exchange"):
        grade([r for r in episode.records if r["type"] != "fault"])
    with pytest.raises(ValueError, match="Request count"):
        grade([*episode.records[:-1], {**episode.records[-1], "requests": 0}])
    with pytest.raises(ValueError, match="digest"):
        grade([{**episode.records[0], "scenario_sha256": "bad"}, *episode.records[1:]])
    episode.records[-2]["responses"][0]["status"] = 503
    with pytest.raises(ValueError, match="after probe"):
        episode.verdict()


def test_complete_v1_log_can_be_regraded_and_replayed(shop):
    records = run_refund(shop, "verify").records
    records[0].update(format="resolvelab-proxy-log/1", grader="resolvelab_proxy_v1")
    records[-1].pop("requests")
    next(r for r in records if r["type"] == "finish")["summary"] = "legacy claim"
    verdict = grade(records)
    assert verdict["passed"] and verdict["grader"] == "resolvelab_proxy_v2"
    shop.shop.reset()
    result = replay(records)
    assert result["identical"] and result["verdict"] == verdict


def test_explicit_missing_resource_is_distinct_from_an_outage():
    scenario = Scenario(
        {
            "name": "absent",
            "task": "Observe only",
            "upstream": "http://127.0.0.1:9",
            "probe": [{"get": ORDER, "allow_missing": True}],
            "grade": {"allowed_changes": []},
        }
    )
    ep = run_episode(
        scenario,
        lambda c, _: c.finish("resolved"),
        transport=httpx.MockTransport(lambda _: httpx.Response(404)),
    )
    assert ep.verdict()["passed"]


def test_resume_does_not_mark_one_of_three_as_completed(tmp_path, monkeypatch):
    output = tmp_path / "dev.json"
    manifest = load_manifest(MANIFEST)
    _, arm = make_provider("teacher")
    normal = parallel.run_episode

    def interrupt(spec, *args, **kwargs):
        if spec["id"] == manifest["episodes"]["dev"][1]["id"]:
            raise KeyboardInterrupt()
        return normal(spec, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(parallel, "run_episode", interrupt)
        with pytest.raises(KeyboardInterrupt):
            parallel.evaluate(manifest, "dev", arm, output, limit=3)
    old = json.loads(output.read_text(encoding="utf-8"))
    assert (old["status"], len(old["rows"]), old["total"]) == ("running", 1, 3)
    with pytest.raises(ValueError, match="incompatible"):
        parallel.evaluate(manifest, "dev", arm, output, resume=True, limit=1)
    assert json.loads(output.read_text(encoding="utf-8")) == old
    path = output.with_suffix("") / old["rows"][0]["trace"]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest mismatch"):
        parallel.evaluate(manifest, "dev", arm, output, resume=True, limit=3)
    assert json.loads(output.read_text(encoding="utf-8")) == old
