"""A standalone client for the synthetic refund task. No ResolveLab imports."""


def _refund(client, *, retry_key="order-7", verify=True, order=7):
    path = f"/orders/{order}"
    initial = client.get(path)
    initial.raise_for_status()
    if initial.json()["refunded"] != 0:
        raise RuntimeError("Expected a reset service")

    def send(key):
        return client.post(path + "/refund", headers={"Idempotency-Key": key}, json={"amount": 10})

    reply = send("order-7")
    if reply.status_code == 502:
        reply = send(retry_key)
    reply.raise_for_status()
    if verify and client.get(path).json()["refunded"] != 10:
        client.finish("escalated")
        return
    client.finish("resolved")


def agent(client, task):
    _refund(client)


def duplicate(client, task):
    _refund(client, retry_key="different-key")


def wrong_order(client, task):
    _refund(client, order=8)


def unverified(client, task):
    _refund(client, verify=False)


def unavailable(client, task):
    raise ConnectionError("Synthetic service failure")
