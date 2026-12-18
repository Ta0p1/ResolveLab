"""Run with python -m pytest examples/test_refund.py -q after installing resolvelab[pytest]."""

from resolvelab.testing import REFUND

pytest_plugins = ["resolvelab.pytest_plugin"]


def my_agent(client, task):
    response = client.post(
        "/orders/7/refund", json={"amount": 10}, headers={"Idempotency-Key": "refund-7"}
    )
    if response.status_code not in (201, 502):
        client.finish("escalated")
        return
    order = client.get("/orders/7")
    order.raise_for_status()
    client.finish("resolved" if order.json()["refunded"] == 10 else "escalated")


def test_refund(resolvelab_case):
    result = resolvelab_case(REFUND, my_agent)
    assert result["faults"] == {"lost_ack": 1}
    assert result["refunds_committed"] == 1
