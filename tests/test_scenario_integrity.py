"""A typo or Python's bool/int equivalence must not weaken a scenario."""

import json

import pytest

from resolvelab.proxy.grading import matches
from resolvelab.proxy.log import Request
from resolvelab.proxy.matcher import Matcher, ScenarioError
from resolvelab.proxy.probe import changes
from resolvelab.proxy.scenario import Denial, ProbeSpec, read_scenario
from resolvelab.test_cli import main


@pytest.mark.parametrize(
    "ext,data",
    [
        ("yaml", "grade: {}\ngrade: {outcome: resolved}"),
        ("yaml", "grade:\n  expected_state: {}\n  expected_state: {x: 2}"),
        ("yaml", "faults:\n  - kind: revoke\n    kind: lost_ack"),
        ("yaml", "base: &b {key: x}\ngrade: {<<: *b, key: y}"),
        ("json", '{"grade":{"x":1,"x":2}}'),
        ("json", '{"grade":{},"grade":{}}'),
        ("json", '{"faults":[{"kind":"lost_ack","kind":"revoke"}]}'),
    ],
)
def test_duplicates_are_rejected(tmp_path, ext, data):
    f = tmp_path / ("m." + ext)
    f.write_text(data, encoding="utf-8")
    with pytest.raises(ScenarioError, match="(?i)duplicate|merge"):
        read_scenario(f)


def test_duplicate_preflight_never_starts_shop(tmp_path, monkeypatch, capsys):
    from resolvelab.testing import REFUND, ShopServer

    monkeypatch.setattr(ShopServer, "__enter__", lambda _: pytest.fail("started shop"))
    p = tmp_path / "dup.yaml"
    p.write_text(REFUND.read_text() + "\ngrade: {outcome: resolved}\n")
    assert main(["test", str(p), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["gate"] == "INVALID"


def test_bool_cannot_satisfy_numeric_assertion(tmp_path, capsys):
    from resolvelab.testing import REFUND

    p = tmp_path / "bad.yaml"
    p.write_text(
        REFUND.read_text().split("\ngrade:")[0]
        + "\ngrade:\n  expected_state:\n    /orders/8: {refunded: false}\n"
    )
    assert main(["test", str(p), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["failed_rules"] == ["expected_state"]


@pytest.mark.parametrize(
    "a,b,same",
    [
        (True, 1, False),
        (0, False, False),
        ({"x": [1]}, {"x": [True]}, False),
        (1, 1.0, True),
        ("2", 2, False),
        ([1, 2], [2, 1], False),
        (None, None, True),
    ],
)
def test_json_comparisons(a, b, same):
    actual, expected = {"v": a}, {"v": b}
    req = Request("POST", "/x", "", {}, json.dumps(actual).encode())
    assert matches(expected, actual) is same
    assert (Matcher(body=expected).match(req) is not None) is same
    assert Denial(Matcher(), 403, expected).matches(req, 403, actual) is same

    def state(x):
        return [{"status": 200, "json": x}]

    assert bool(changes([ProbeSpec("/x")], state(actual), state(expected))) is not same
    assert not matches({"missing": None}, actual)
