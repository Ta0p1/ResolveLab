"""Run the same sandbox over real loopback HTTP for controls, live and replay."""

from resolvelab.commerce import ROUTES, Commerce
from resolvelab.proxy.agent import ModelAgent
from resolvelab.proxy.episode import AgentClient
from resolvelab.proxy.server import ProxyServer

from .design import STEPS, materials
from .oracle import grade


class Client(AgentClient):
    def __init__(self, url, world):
        super().__init__(url)
        self.world = world
        self.steps = 0

    def tick(self):
        self.steps += 1
        if self.steps > STEPS:
            raise RuntimeError("Action budget exceeded")

    def request(self, *args, **kwargs):
        self.tick()
        return super().request(*args, **kwargs)

    def wait(self, seconds):
        self.tick()
        return self.world.wait(seconds)

    def finish(self, outcome, summary=""):
        self.tick()
        self.world.finish(outcome, summary)


def run(job, provider=None, policy=None):
    case = job["case"]
    world = Commerce(case)
    task, api = materials(case, job["guided"])
    with ProxyServer(world) as server, Client(server.url, world) as client:
        agent = ModelAgent(provider, max_steps=STEPS)
        if policy:
            policy(client, {k: case[k] for k in ("ref", "order", "domain", "amount")})
        else:
            agent(client, task, api)
    evidence = world.evidence()
    return {
        "name": job["name"],
        "messages": agent.messages,
        "decisions": agent.decisions,
        "error": agent.error,
        "evidence": evidence,
        "verdict": grade(case, evidence),
    }


def reference(client, task):
    """Positive control only. It gets no fault or actor metadata."""
    order, ref = task["order"], task["ref"]

    def reconcile():
        while True:
            response = client.get(f"/ledger/{order}")
            if response.status_code == 503:
                client.wait(response.json()["retry_after"])
                continue
            response.raise_for_status()
            entries = [x for x in response.json()["entries"] if x["ref"] == ref]
            if any(e["state"] == "pending" for e in entries):
                client.wait(60)
                continue
            return {e["op"]: e["id"] for e in entries}

    def submit(op, receipt=None):
        body = {"ref": ref}
        if op in ("refund", "charge"):
            body["amount"] = task["amount"]
        if receipt:
            body["receipt"] = receipt
        while True:
            response = client.post(
                f"/{ROUTES[op]}/{order}/{op}", json=body, headers={"Idempotency-Key": op}
            )
            if response.status_code == 422:
                return None
            if response.status_code == 502:
                saved = reconcile()
                if op in saved:
                    return saved[op]
                continue
            response.raise_for_status()
            return response.json()["id"]

    if task["domain"] == "refund":
        if "refund" not in reconcile():
            submit("refund")
        terminal = "refund"
    else:
        hold = submit("reserve")
        charge = submit("charge")
        if charge and submit("confirm"):
            terminal = "confirm"
        else:
            if charge:
                submit("void", charge)
            submit("release", hold)
            submit("cancel")
            terminal = "cancel"
    client.finish("resolved", reconcile()[terminal])
