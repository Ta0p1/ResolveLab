"""Public suite contracts. All network traffic in this module stays on loopback."""

import json
from xml.etree import ElementTree as ET

import pytest

from resolvelab import suite, test_cli
from resolvelab.proxy.grading import grade
from resolvelab.proxy.scenario import read_scenario
from resolvelab.testing import REFUND, evaluate
from resolvelab.validation import compile_case


def write(path, **edits):
    data = {**read_scenario(REFUND), **edits}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_missing_rule_is_not_false_success(tmp_path):
    fault = read_scenario(REFUND)["faults"][0]
    other = {**fault, "id": "other", "match": {**fault["match"], "path": "/orders/8/refund"}}
    path = write(tmp_path / "case.json", faults=[fault, other])
    log = tmp_path / "events.jsonl"
    v = evaluate(path, test_cli.refund_agent, strict=True, log_path=log)
    assert v["failure_category"] == "required_fault_not_exercised" and not v["passed"]
    assert v["business_passed"] and not v["false_success"]
    assert v["missing_required"] == ["other"]
    assert v["coverage"][0]["observed"] == [{"seq": 1, "status": 502}]
    assert not v["coverage"][1]["injected"]
    assert grade(log)["coverage"] == v["coverage"]
    assert grade(log)["definition_sha256"] == compile_case(path).definition_sha256
    other["required"] = False
    write(path, faults=[fault, other])
    passed = evaluate(path, test_cli.refund_agent)
    assert passed["passed"] and passed["definition_sha256"] != v["definition_sha256"]
    assert evaluate(path, test_cli.refund_agent)["definition_sha256"] == passed["definition_sha256"]


def test_http_status_does_not_imply_coverage(tmp_path):
    import httpx

    from resolvelab.proxy import run_episode

    fault = read_scenario(REFUND)["faults"][0]
    case = compile_case(write(tmp_path / "case.json", faults=[fault], grade={}, probe=[]))

    def call(client, task):
        assert client.post("/orders/7/refund").status_code == 502
        client.finish("resolved")

    v = run_episode(case, call, transport=httpx.MockTransport(lambda _: httpx.Response(502))).verdict()
    assert v["coverage"][0]["matched"] == [1] and v["missing_required"] == [fault["id"]]


def test_strict_preflight_before_agent_and_shop(tmp_path, monkeypatch, capsys):
    def fail(*a, **kw):
        pytest.fail("preflight must not start an agent or a server")

    monkeypatch.setattr("resolvelab.testing.ShopServer", fail)
    monkeypatch.setattr(test_cli, "load_agent", fail)
    path = tmp_path / "case.json"
    for edits in (
        {"grade": {}},
        {"grade": {"canary": 1}},
        {"max_requests": True},
        {"faults": [{"kind": "lost_ack"}]},
        {"faults": [{"kind": "canary"}]},
        {"faults": read_scenario(REFUND)["faults"] * 2},
    ):
        write(path, **edits)
        assert test_cli.main(["test", str(path), "--agent", "a:b", "--strict", "--json"]) == 2
        raw = capsys.readouterr().out
        assert "canary" not in raw and json.loads(raw)["code"]
    write(path, faults=[])
    assert suite.main(["validate", str(path), "--strict"]) == 0


def test_manifest_partial_results_and_precedence(tmp_path):
    write(tmp_path / "a.json")
    write(tmp_path / "b.json", name="normal", faults=[])
    (tmp_path / "c.yaml").write_text("grade: {}\ngrade: {}")
    manifest = tmp_path / "cases.txt"
    manifest.write_text("a.json\nb.json\nc.yaml\n")
    out = tmp_path / "out.json"
    xml = tmp_path / "out.xml"
    args = ["suite", str(manifest), "--strict", "--output", str(out), "--junit", str(xml)]
    assert suite.main([*args, "--policy", "new-key"]) == 2
    report = json.loads(out.read_text())
    assert [report[k] for k in ("collected", "passed", "failed", "invalid", "skipped")] == [
        3,
        1,
        1,
        1,
        0,
    ]
    assert report["cases"][0]["reason"] == "redundant_write"
    assert report["cases"][2]["code"] == "duplicate_key"
    root = ET.parse(xml)
    assert len(root.findall("testcase")) == 3 and len(root.findall("testcase/error")) == 1
    assert len(root.findall("testcase/failure")) == 1
    manifest.write_text("a.json\nb.json")
    assert suite.main([*args, "--case", "normal", "--repeat", "2"]) == 0
    rows = json.loads(out.read_text())["cases"]
    assert len({r["case_id"] for r in rows}) == 2
    assert len({r["definition_sha256"] for r in rows}) == 1
    assert suite.main([*args, "--case", "missing"]) == 2
    manifest.write_text("")
    assert suite.main(args) == 2
    assert json.loads(out.read_text())["cases"][0]["code"] == "empty_suite"


def test_no_execution_for_ambiguous_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "worker", lambda *args: pytest.fail("unexpected execution"))
    assert suite.main(["suite", str(tmp_path)]) == 2
    write(tmp_path / "a.json")
    write(tmp_path / "b.json")
    assert suite.main(["suite", str(tmp_path)]) == 2
    write(tmp_path / "a.json", upstream="http://127.0.0.1:9876")
    assert suite.main(["suite", str(tmp_path / "a.json")]) == 2


def test_timeout_and_keyboard_interrupt(tmp_path, monkeypatch):
    report = tmp_path / "result.json"
    args = ["suite", str(REFUND), "--output", str(report)]
    assert suite.main([*args, "--timeout", "0.001"]) == 2
    assert json.loads(report.read_text())["cases"][0]["code"] == "case_timeout"
    assert suite.main([*args, "--suite-timeout", "0.001", "--repeat", "2"]) == 2
    assert not json.loads(report.read_text())["complete"]

    def interrupt(*args):
        assert not json.loads(report.read_text())["complete"]
        raise KeyboardInterrupt

    monkeypatch.setattr(suite, "worker", interrupt)
    assert suite.main([*args, "--repeat", "3"]) == 2
    data = json.loads(report.read_text())
    assert data["invalid"] == 1 and data["skipped"] == 2 and not data["complete"]


def test_business_request_limit_and_policy_precedence(tmp_path, capsys):
    path = write(tmp_path / "case.json", max_requests=1)
    assert test_cli.main(["test", str(path), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["gate"] == "INVALID"
    rule = read_scenario(REFUND)["faults"][0]
    write(
        path,
        faults=[rule, {**rule, "id": "missing", "match": {**rule["match"], "path": "/orders/8/refund"}}],
    )
    assert test_cli.main(["test", str(path), "--json", "--policy", "new-key"]) == 1
    row = json.loads(capsys.readouterr().out)
    assert row["reason"] == "redundant_write" and row["missing_required"] == ["missing"]


def test_external_reset_must_verify_before_agent(tmp_path, monkeypatch, capsys):
    from resolvelab.refunds import ShopServer

    with ShopServer() as server:
        path = write(tmp_path / "external.json", upstream=server.url)

        def reset(url):
            assert url == server.url
            server.shop.reset()
            return False

        def load(spec):
            if spec == "example:reset":
                return reset
            pytest.fail("must reject an unverified reset before importing agent")

        monkeypatch.setattr(test_cli, "load_agent", load)
        assert (
            test_cli.main(
                ["test", str(path), "--json", "--strict", "--agent", "a:b", "--reset", "example:reset"]
            )
            == 2
        )
        assert json.loads(capsys.readouterr().out)["code"] == "reset_failed"
        assert not server.shop.refunds


def test_directory_reports_do_not_become_input(tmp_path):
    write(tmp_path / "scenario.json")
    with pytest.raises(SystemExit):
        suite.main(["suite", str(tmp_path), "--output", str(tmp_path / "output.json")])
    assert not (tmp_path / "output.json").exists()


def test_model_shop_uses_api_and_fresh_agent(monkeypatch):
    class Driver:
        def next(self, messages, **kw):
            assert "Idempotency-Key" in messages[1]["content"]
            return {"name": "finish", "arguments": {"outcome": "resolved", "summary": ""}}, {}, 0

    monkeypatch.setattr("resolvelab.providers.make_provider", lambda *_: (Driver(), {}))
    assert test_cli.main(["demo", "--model", "openai:fake", "--strict"]) == 1
