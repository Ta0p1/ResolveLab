"""Generate eight crossed multi-fault templates and validate them without inference."""

import argparse
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from resolvelab.proxy.server import ProxyServer
from resolvelab.transactions.policy import AuthorizedCommerce, resolution

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import design, episode, oracle, study
from benchmarks.recovery.run_recovery import load


def templates(rng):
    """Cross four outcomes with prior peer activity. Bound worst-case reference steps."""

    def fault(op, mode, *, outage=True):
        item = {"op": op, "mode": mode}
        if mode != "reject":
            item["stale"] = rng.randint(22, 60)
            if outage:
                item["outage"] = rng.randint(2, 9)
        if mode == "delay":
            item["delay"] = rng.randint(13, 39)
        return item

    cases = []
    for peer in (True, False):
        scripts = [
            [fault("refund", "drop"), fault("refund", "drop"), fault("refund", "delay")],
            [fault("reserve", "drop"), fault("charge", "delay"), fault("confirm", "lost")],
            [
                fault("reserve", "delay"),
                fault("charge", "reject"),
                fault("release", "delay"),
                fault("cancel", "lost"),
            ],
            [
                fault("reserve", "lost"),
                fault("charge", "delay"),
                fault("confirm", "reject"),
                fault("void", "delay"),
                fault("release", "lost", outage=False),
                fault("cancel", "lost", outage=False),
            ],
        ]
        for script in scripts:
            domain = "refund" if script[0]["op"] == "refund" else "checkout"
            cases.append({"domain": domain, "prior": ["peer"] if peer else [], "script": script})
    rng.shuffle(cases)
    for case in cases:
        design.validate(case)
    return cases


def _exercise(world, case):
    """Inject a wrong-intent attempt, then give the reference only its public task."""
    task = {k: case[k] for k in ("domain", "order", "ref", "amount")}
    with ProxyServer(world) as server, episode.Client(server.url, world) as client:
        op = "refund" if case["domain"] == "refund" else "charge"
        result = client.post(
            f"/payments/{case['order']}/{op}",
            json={"ref": case["peer"], "amount": case["amount"]},
            headers={"Idempotency-Key": "other-worker"},
        )
        if result.status_code != 403:
            raise ValueError("Foreign write was not refused")
        episode.reference(client, task)
    return world.evidence(), client.steps


def control(case, dsn=None):
    evidence, steps = _exercise(AuthorizedCommerce(case), case)
    if (
        not oracle.grade(case, evidence)["passed"]
        or resolution(case, evidence)["decision"] != "verified"
    ):
        raise ValueError("Multi-fault control failed")
    if dsn:
        from resolvelab.transactions.postgres import PostgresCommerce

        service = PostgresCommerce.create(dsn, case, authorized=True)
        try:
            if _exercise(service, case) != (evidence, steps) or service.resolution() != resolution(
                case, evidence
            ):
                raise ValueError("PostgreSQL behavior differs from memory")
        finally:
            service.discard()
    return steps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="mode")
    generate = sub.add_parser("generate")
    generate.add_argument("output", type=Path)
    generate.add_argument("--seed", type=int, help="Use only for reproducible public controls")
    check = sub.add_parser("check")
    check.add_argument("folder", type=Path, help="Prepared primary matrix with additional templates")
    check.add_argument("--postgres", action="store_true")
    args = parser.parse_args()
    if args.mode == "generate":
        data = templates(random.SystemRandom() if args.seed is None else random.Random(args.seed))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(data, output, indent=2)
        print("Saved", len(data), "additional templates", design.digest(data))
        return
    matrix = load(args.folder / "matrix.json")
    study.verify(matrix)
    cases = [
        j["case"]
        for j in matrix["plan"]["jobs"]
        if j["holdout"] and j["arm"] == "fault" and not j["guided"] and not j["repeat"]
    ]
    if not cases:
        parser.error("Expected a matrix with additional templates")
    dsn = None
    if args.postgres:
        from resolvelab.transactions.postgres import install

        dsn = os.environ.get("RESOLVELAB_POSTGRES_DSN", "").strip()
        if not dsn:
            parser.error("Set RESOLVELAB_POSTGRES_DSN to a disposable database")
        install(dsn)
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda c: control(c, dsn), cases))
    print(
        len(counts),
        "protected controls passed, steps",
        min(counts),
        "to",
        max(counts),
        "postgres",
        bool(dsn),
    )


if __name__ == "__main__":
    main()
