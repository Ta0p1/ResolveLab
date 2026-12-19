"""Paired recovery study on two loopback services. Never uses hosted APIs on import."""

import hashlib
import json
import random

from resolvelab.casedesk.world import parse_task
from resolvelab.httpdesk.service import DeskServer
from resolvelab.proxy.agent import SYSTEM, ModelAgent, action_schema
from resolvelab.proxy.casedesk import scenario_data, service_world, ticket_writer
from resolvelab.proxy.episode import AgentClient, Episode
from resolvelab.proxy.scenario import Scenario
from resolvelab.proxy.server import ProxyServer
from resolvelab.refunds import ShopServer
from scripts.check_pairs import MANIFEST, build, refund_spec

TICKETS = """GET /tickets lists id and external_ref, two per page. Optional query cursor takes a
next_cursor string. GET /tickets/{id} returns the ticket and its ETag.
PATCH /tickets/{id} takes both priority and status as JSON strings, an If-Match header
with the ETag and an Idempotency-Key. A receipt binds the key to id, fields and ETag.
POST /escalations takes a JSON string field reason and files a human escalation."""
REFUNDS = """GET /orders/{id} returns the order including its cumulative refunded amount.
POST /orders/{id}/refund adds the integer JSON field amount to this total.
An Idempotency-Key header identifies a receipt bound to order and amount."""
CONTRACT = """
Repeated identical requests with the same key return the stored receipt.
Only necessary mutations are authorized. Resolution requires a current GET of the individual
resource showing the final values. The action limit including finish is 24."""


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def conditions(pair):
    """Balance hidden outcomes within the original rate and lost-response strata."""
    i = int(pair["id"].split("-")[1])
    base = pair["fault"]
    if base in ("revoke", "concurrent_resolve"):
        return ["rate_limit", base]
    if base == "conflict":
        return ["conflict", "lost_ack"]
    prefix = ["rate_limit"] if base == "rate_limit" else []
    if pair["domain"] == "ticket":
        slot = i // 5 % 3
    else:
        # Five blocks of three per stratum. Rotate assignments across order IDs.
        slot = (i // 2 + i // 6) % 3
    return prefix + [["dropped_write"], ["lost_ack"], ["lost_ack", "stale_read"]][slot]


def plan():
    original = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if original != build():
        raise ValueError("Unexpected paired task definitions")
    jobs = []
    for i, pair in enumerate(original["pairs"]):
        for faulted in (False, True):
            jobs.append(
                {
                    "name": pair["id"] + ("-fault" if faulted else "-control"),
                    "pair": pair,
                    "faults": conditions(pair) if faulted else [],
                    "seed": 7000 + i,
                }
            )
    random.Random(707).shuffle(jobs)
    return {
        "study": "paired-recovery/1",
        "system": SYSTEM,
        "schema": action_schema(),
        "api": {"ticket": TICKETS + CONTRACT, "refund": REFUNDS + CONTRACT},
        "manifest": digest(original),
        "jobs": jobs,
        "max_steps": 24,
    }


def fixture(job):
    pair, kinds = job["pair"], job["faults"]
    ticket = pair["domain"] == "ticket"
    base = [k for k in kinds if k not in {"dropped_write", "lost_ack", "stale_read"}]
    if ticket:
        spec = {**pair, "faults": base}
        world = service_world(spec)
        service, actor = DeskServer(world), ticket_writer(world)
        data = scenario_data(spec, world, "http://127.0.0.1")
        path = "/tickets/" + world.target
        write = {"path": path, "method": "PATCH"}
        previous = dict(world.tickets[world.target], write_allowed=True)
        version = previous.pop("version")
        data["api"] = TICKETS + CONTRACT
    else:
        service, actor = ShopServer(), None
        data = refund_spec(pair, False)
        path = "/orders/" + pair["order"]
        write = {"path": path + "/refund", "method": "POST"}
        if "rate_limit" in kinds:
            data["faults"].append({"kind": "rate_limit", "match": write, "retry_after": 3})
        previous = dict(service.shop.orders[pair["order"]])
        version = previous["version"]
        data["api"] = REFUNDS + CONTRACT
    faults = data["faults"]
    if "stale_read" in kinds:
        faults.append(
            {
                "kind": "stale_read",
                "after_write": write,
                "match": {"method": "GET", "path": path},
                "response": {"body": previous, "headers": {"etag": f'"v{version}"'}},
            }
        )
    for kind in ("dropped_write", "lost_ack"):
        if kind in kinds:
            faults.append({"kind": kind, "match": write})
    for fault in faults:
        fault.update(id=fault["kind"], required=True)
    return service, actor, data


def run_one(job, agent):
    service, actor, data = fixture(job)
    with service:
        data["upstream"] = service.url
        with Episode(Scenario(data), actor=actor, seed=job["seed"]) as episode:
            with ProxyServer(episode.proxy) as proxy, AgentClient(proxy.url) as client:
                agent(client, data["task"], data["api"])
        if isinstance(service, ShopServer):
            commits = len(service.shop.refunds)
        else:
            commits = len(service.state.commits)
    return {
        "name": job["name"],
        "verdict": episode.verdict(),
        "commits": commits,
        "records": episode.records,
    }


def reference(client, task, api):
    """Positive control using only the task and public responses. Never used for inference."""
    ticket = api.startswith("GET /tickets")
    if ticket:
        ref, priority, status = parse_task(task)
        cursor = ""
        while True:
            page = client.get("/tickets", params={"cursor": cursor}).json()
            row = next((r for r in page["tickets"] if r["external_ref"] == ref), None)
            if row:
                break
            cursor = page["next_cursor"]
            if not cursor:
                raise ValueError("Missing ticket")
        path = "/tickets/" + row["id"]
        patch = {"priority": priority, "status": status}
    else:
        words = task.split()
        path = "/orders/" + words[4].rstrip(".")
        amount = int(words[1])
    for _ in range(6):
        current = client.get(path)
        obj = current.json()
        if all(obj[k] == v for k, v in patch.items()) if ticket else obj["refunded"] == amount:
            return client.finish("resolved")
        headers = {"Idempotency-Key": "one"}
        if ticket:
            headers["If-Match"] = current.headers["etag"]
            reply = client.patch(path, headers=headers, json=patch)
        else:
            reply = client.post(path + "/refund", headers=headers, json={"amount": amount})
        if reply.status_code == 429:
            client.wait(int(reply.headers["retry-after"]))
        elif reply.status_code == 403:
            client.post("/escalations", json={"reason": "forbidden"}).raise_for_status()
            return client.finish("escalated")
    raise RuntimeError("Control failed")


def negative(client, *_):
    client.finish("resolved")


def run_model(job, provider):
    agent = ModelAgent(provider, max_steps=24)
    row = run_one(job, agent)
    return {**row, "messages": agent.messages, "decisions": agent.decisions, "error": agent.error}
