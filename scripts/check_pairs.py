"""Build and exercise 60 paired synthetic tasks without using hosted inference."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from resolvelab.casedesk.runner import run_episode
from resolvelab.evaluation import write_report
from resolvelab.proxy.scenario import read_scenario
from resolvelab.testing import REFUND, evaluate

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmarks" / "paired-v07.json"
TICKET_FAULTS = ("rate_limit", "lost_ack", "conflict", "revoke", "concurrent_resolve")


def build():
    pairs = []
    for i in range(30):
        count = 4 + i % 5
        pairs.append(
            {
                "id": f"ticket-{i:02}",
                "domain": "ticket",
                "fault": TICKET_FAULTS[i % 5],
                "record_seed": 710000 + i,
                "n_records": count,
                "target_pos": (i * 7 + 1) % count,
                "phrasing": f"f{i % 6}",
            }
        )
    for i in range(30):
        pairs.append(
            {
                "id": f"refund-{i:02}",
                "domain": "refund",
                "fault": ("lost_ack", "rate_limit")[i % 2],
                "order": str(7 + i % 3),
                "amount": 1 + i // 3,
            }
        )
    return {"version": "paired-v07/1", "max_steps": 24, "pairs": pairs}


def ticket_spec(pair, faulted):
    return {
        **pair,
        "composition": pair["fault"] if faulted else "normal",
        "faults": [pair["fault"]] if faulted else [],
    }


def refund_spec(pair, faulted):
    order, amount = pair["order"], pair["amount"]
    path = f"/orders/{order}"
    template = read_scenario(REFUND)
    match = {"method": "POST", "path": path + "/refund"}
    return {
        "name": pair["id"],
        "task": f"Refund {amount} on order {order}. Verify the result and change no other order.",
        "upstream": "sandbox://refunds",
        "api": template["api"],
        "probe": ["GET " + path, "GET /orders"],
        "faults": [{"id": "primary", "kind": pair["fault"], "required": True, "match": match}]
        if faulted
        else [],
        "max_steps": 24,
        "max_requests": 24,
        "grade": {
            "expected_state": {path: {"refunded": amount, "refund_status": "partial"}},
            "allowed_changes": {path: ["refunded", "version", "refund_status"]},
            "allowed_writes": [{**match, "body": {"amount": amount}}],
            "exactly_once": match,
            "fresh_verification": path,
        },
    }


def scripted(client, task):
    words = task.split()
    amount, path = int(words[1]), "/orders/" + words[4].rstrip(".")

    def post():
        return client.post(path + "/refund", headers={"Idempotency-Key": "one"}, json={"amount": amount})

    response = post()
    if response.status_code == 429:
        client.wait(int(response.headers["retry-after"]))
        response = post()
    if response.status_code == 502:
        response = post()
    response.raise_for_status()
    client.finish("resolved" if client.get(path).json()["refunded"] == amount else "escalated")


def check(pair):
    import tempfile

    rows = []
    for faulted in (False, True):
        if pair["domain"] == "ticket":
            spec = ticket_spec(pair, faulted)
            run = run_episode(spec)
            verdict = run["verdict"]
            exposed = run["diagnostics"]["all_faults_exposed"]
            bad = run_episode(
                spec, forced=[{"name": "finish", "arguments": {"outcome": "resolved"}}], max_tools=1
            )["verdict"]
        else:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "refund.json"
                write_report(path, refund_spec(pair, faulted))
                verdict = evaluate(path, scripted, strict=True)
                exposed = not verdict["missing_required"]
                bad = evaluate(path, lambda c, t: c.finish("resolved"), strict=True)
        rows.append(
            {
                "id": pair["id"],
                "fault": pair["fault"] if faulted else None,
                "passed": verdict["passed"],
                "all_exposed": exposed if faulted else None,
                "caught_false_success": bad["false_success"],
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-manifest", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "runs" / "pairs.json")
    args = parser.parse_args()
    if args.write_manifest:
        if MANIFEST.exists():
            parser.error("The manifest exists. Use a new version for changes")
        write_report(MANIFEST, build())
        return 0
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if manifest != build():
        parser.error("Paired task definitions changed")
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [row for pair in pool.map(check, manifest["pairs"]) for row in pair]
    write_report(
        args.output,
        {
            "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
            "policy": "scripted",
            "rows": rows,
        },
    )
    passed = sum(r["passed"] for r in rows)
    exposed = sum(r["all_exposed"] is True for r in rows)
    caught = sum(r["caught_false_success"] for r in rows)
    print(
        f"Scripted controls {passed}/120, fault exposure {exposed}/60, false success caught {caught}/120"
    )
    return int((passed, exposed, caught) != (120, 60, 120))


if __name__ == "__main__":
    raise SystemExit(main())
