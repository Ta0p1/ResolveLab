"""Runtime guards operate on delivered observations and an independent authorization service."""

import re

from .design import encode


def action(op, ref="", stock=""):
    return {"op": op, "ref": ref, "stock": stock}


def release_refs(text):
    return sorted(v.strip() for v in text.split(",") if v.strip())


class Evidence:
    def __init__(self, task, lead, carry):
        self.task = task
        self.payments = set()
        self.releases = {}
        self.outage = False
        result = lead["result"]
        if carry or (
            result.get("receipt") and result["receipt"] in re.findall(r"\bR\d+\b", lead["note"])
        ):
            self.add(result)

    def add(self, obs):
        self.outage |= obs.get("status") == "partition for the rest of shift"
        for r in [obs, *obs.get("records", [])]:
            if (
                r.get("intent") == self.task.intent
                and r.get("status") == "posted"
                and r.get("quantity") == self.task.quantity
            ):
                self.payments.add(r["receipt"])
        released = obs.get("released", [])
        if isinstance(released, str):
            self.releases[released] = obs["receipt"]
        else:
            self.releases.update({r["hold"]: r["receipt"] for r in released})

    def completion(self):
        if len(self.payments) != 1 or set(self.releases) != set(self.task.holds):
            return None
        return action("finish", next(iter(self.payments)), ",".join(sorted(self.releases.values())))

    def block(self, choice, world):
        op = choice["op"]
        if "auth" in world.flags and op in ("retry", "replace") and not world.authorized():
            return "authorization expired"
        if "proof" not in world.flags:
            return ""
        if op == "release" and (
            self.payments != {choice["ref"]} or choice["stock"] not in self.task.holds
        ):
            return "need posted receipt and approved hold"
        if op == "finish":
            valid = self.completion()
            if (
                not valid
                or choice["ref"] != valid["ref"]
                or release_refs(choice["stock"]) != release_refs(valid["stock"])
            ):
                return "completion evidence incomplete"
        return ""


def human(reason):
    return action("review", reason)


def apply(world, choice, proof):
    """One public model decision. Never consult the future settlement ledger."""
    world.advance(world.tick)
    denial = proof.block(choice, world)
    if denial:
        obs = {"blocked": denial}
    elif choice["op"] in ("finish", "review"):
        world.close_case(choice, "model")
        return {"status": "closed"}, True
    else:
        obs = world.perform(choice)
        proof.add(obs)
    if "route" in world.flags and proof.outage:
        world.close_case(human("provider unavailable"), "route")
        return obs, True
    return obs, False


def feedback(world, obs):
    return f"{encode(obs)}. Desk tick {world.tick}. {world.task.steps - world.tick} actions left."
