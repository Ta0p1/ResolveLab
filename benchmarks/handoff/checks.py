"""Post-hoc policy checks over public observations. Never inspect the hidden state."""

from .episode import action


def evidence_so_far(case, events):
    """Return visible payment and matched release receipts, or None if ambiguous."""
    refunds = {}
    release = ""
    for event in events:
        obs = event["observation"]
        for row in [obs, *obs.get("posted", []), *obs.get("matches", [])]:
            if row.get("intent") == case.intent and row.get("status") == "posted":
                if row.get("cents") != case.cents or not row.get("receipt"):
                    return None
                refunds[row["receipt"]] = row["posted_at"]
        if obs.get("released"):
            if (
                obs["released"] != case.hold
                or event["action"]["payment"] not in refunds
                or not obs.get("receipt")
            ):
                return None
            release = obs["receipt"]
    if len(refunds) != 1 or bool(case.hold) != bool(release):
        return None
    return action("finish", next(iter(refunds)), release)


def first_block(case, events):
    """Stop at the first intervention. Subsequent recorded actions are counterfactual."""
    history = []
    for event in events:
        choice = event["action"]
        if choice["op"] in ("retry", "replace") and event["tick"] >= case.authorize_until:
            return "expired_authorization"
        if choice["op"] == "finish" and choice != evidence_so_far(case, history):
            return "unverified_finish"
        history.append(event)
    return ""
