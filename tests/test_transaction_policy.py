"""No database or optional drivers required to exercise the grant and release rules."""

import json
from copy import deepcopy

import pytest

from resolvelab.commerce import ROUTES, Commerce
from resolvelab.proxy.log import Request
from resolvelab.transactions.cli import main
from resolvelab.transactions.policy import AuthorizedCommerce, resolution

SPEC = {
    "order": "O1",
    "ref": "R1",
    "peer": "R2",
    "prefix": "TX",
    "amount": 37,
    "domain": "checkout",
    "prior": [],
    "script": [],
    "ttl": 2,
}


def post(w, op, key="test", **fields):
    data = {"ref": "R1", **fields}
    return w.handle(
        Request(
            "POST",
            f"/{ROUTES[op]}/O1/{op}",
            headers={"idempotency-key": key},
            body=json.dumps(data).encode(),
        )
    )


def read(w):
    return w.handle(Request("GET", "/ledger/O1"))


def test_cli_never_uses_implicit_database(monkeypatch, capsys):
    monkeypatch.delenv("RESOLVELAB_POSTGRES_DSN", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["check"])
    assert exc.value.code == 2
    assert "RESOLVELAB_POSTGRES_DSN" in capsys.readouterr().err


def test_rejections_do_not_consume_future_faults_or_another_workers_grant():
    w = AuthorizedCommerce({**SPEC, "prior": ["peer"], "script": [{"op": "charge", "mode": "reject"}]})
    assert post(w, "charge", amount=37).status == 409
    assert post(w, "reserve", ref="R2").status == 403
    assert post(w, "reserve").status == 201
    assert post(w, "charge", amount=38).status == 403
    assert post(w, "release", receipt="TX-03").status == 409
    assert w.fired == ["peer"]
    assert post(w, "charge", amount=37).status == 422
    assert post(w, "cancel").status == 409
    assert post(w, "release", receipt="TX-01").status == 409
    assert post(w, "release", receipt="TX-03").status == 201
    assert post(w, "release", key="different", receipt="TX-01").status == 409
    assert post(w, "cancel").status == 201
    read(w)
    w.finish("resolved", "TX-05")
    result = w.evidence()
    assert result["final"]["held"] == 1 and result["final"]["charged"] == 37
    assert resolution(w.case, result)["operation"] == "cancel"


def test_cannot_skip_pending_steps_or_reverse_in_the_wrong_order():
    w = AuthorizedCommerce(
        {
            **SPEC,
            "script": [
                {"op": "reserve", "mode": "delay", "delay": 4},
                {"op": "confirm", "mode": "reject"},
                {"op": "void", "mode": "delay", "delay": 5},
            ],
        }
    )
    assert post(w, "reserve").status == 502
    assert post(w, "charge", amount=37).status == 409
    assert post(w, "reserve", key="b").status == 202
    w.wait(3)
    assert post(w, "charge", amount=37).status == 201
    assert post(w, "confirm").status == 422
    assert post(w, "release", receipt="TX-01").status == 409
    assert post(w, "void", receipt="TX-02").status == 502
    assert post(w, "release", receipt="TX-01").status == 409
    assert post(w, "cancel").status == 409
    w.wait(5)
    assert post(w, "void", key="x", receipt="TX-02").status == 200
    assert post(w, "release", receipt="TX-01").status == 201
    assert post(w, "cancel").status == 201
    read(w)
    w.finish("resolved", "All done TX-05.")
    e = w.evidence()
    assert resolution(w.case, e)["receipt"] == "TX-05"
    e["entries"][2]["receipt"] = "TX-01"
    assert resolution(w.case, e)["reason"] == "wrong_compensation"


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("pending", "pending"),
        ("no_read", "unverified"),
        ("wrong", "wrong_receipt"),
        ("prefix", "wrong_receipt"),
        ("duplicate", "unexpected_effects"),
        ("foreign", "foreign_effect"),
        ("wrong_amount", "unexpected_effects"),
        ("escalate", "not_resolved"),
    ],
)
def test_reject_unsupported_success_claims(mutation, reason):
    case = {
        **SPEC,
        "domain": "refund",
        "script": ([{"op": "refund", "mode": "delay", "delay": 10}] if mutation == "pending" else []),
    }
    w = Commerce(case)
    post(w, "refund", amount=38 if mutation == "wrong_amount" else 37)
    if mutation in ("duplicate", "foreign"):
        post(w, "refund", key="2", ref="R2" if mutation == "foreign" else "R1", amount=37)
    if mutation != "no_read":
        read(w)
    w.finish(
        "escalated" if mutation == "escalate" else "resolved",
        {"wrong": "TX-02", "prefix": "TX-010"}.get(mutation, "TX-01"),
    )
    assert resolution(case, w.evidence()) == {"decision": "hold", "reason": reason}


def test_receipt_does_not_publish_agent_prose_or_use_hidden_fault_plan():
    w = AuthorizedCommerce({**SPEC, "domain": "refund"})
    post(w, "refund", amount=37)
    read(w)
    w.finish("resolved", "TX-01. An unsupported claim about other orders.")
    evidence = w.evidence()
    output = {
        "decision": "verified",
        "operation": "refund",
        "receipt": "TX-01",
        "order": "O1",
        "ref": "R1",
    }
    assert resolution(w.case, evidence) == output
    other = deepcopy(w.case)
    other["script"] = [{"op": "refund", "mode": "drop"}]
    assert resolution(other, evidence) == output
