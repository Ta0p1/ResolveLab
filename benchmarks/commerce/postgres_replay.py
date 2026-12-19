"""Reapply frozen primary actions. No hosted inference, externals or edited source traces."""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from resolvelab.commerce import Commerce
from resolvelab.evaluation import write_report
from resolvelab.guarded_commerce import GuardedCommerce
from resolvelab.proxy.agent import ModelAgent, validate
from resolvelab.proxy.episode import AgentClient
from resolvelab.proxy.log import Request, lower_headers
from resolvelab.transactions.policy import AuthorizedCommerce, resolution

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.commerce import analyze, oracle, study
from benchmarks.recovery.run_recovery import CURRENCY, load


def apply(world, decisions):
    """Use HTTPX's request construction with an exclusively local transport."""

    def dispatch(req):
        result = world.handle(
            Request(
                req.method,
                req.url.raw_path.partition(b"?")[0].decode("ascii"),
                req.url.query.decode("ascii"),
                lower_headers(req.headers.multi_items()),
                req.content,
            )
        )
        return httpx.Response(result.status, headers=result.headers, content=result.body)

    agent = ModelAgent(None)
    with AgentClient("http://fixture.invalid", transport=httpx.MockTransport(dispatch)) as client:
        for step in decisions:
            if "action" not in step:
                break
            action = validate(json.loads(step["usage"]["raw_output"]))
            if action != step["action"]:
                raise ValueError("Model output and saved action disagree")
            args = action["arguments"]
            if action["name"] == "http":
                agent.send(client, args)
            elif action["name"] == "wait":
                world.wait(args["seconds"])
            else:
                world.finish(args["outcome"], args["summary"])
                break
    return world.evidence()


def compare(dsn, job, original, authorized):
    from resolvelab.transactions.postgres import PostgresCommerce

    case = job["case"]
    actions = original["decisions"]
    if apply(Commerce(case), actions) != original["evidence"]:
        raise ValueError("Original evidence differs for " + job["name"])
    control = (AuthorizedCommerce if authorized else GuardedCommerce)(case)
    expected = apply(control, actions)
    pg = PostgresCommerce.create(dsn, case, authorized=authorized)
    try:
        actual = apply(pg, actions)
        decision = pg.resolution()
        if actual != expected or pg.evidence() != actual or decision != resolution(case, expected):
            raise ValueError("Storage parity failure for " + job["name"])
    finally:
        pg.discard()
    after = oracle.grade(case, actual)
    if decision["decision"] == "verified" and not after["passed"]:
        raise ValueError("Unverified release for " + job["name"])
    return {
        "name": job["name"],
        "before": original["verdict"],
        "after": after,
        "actions": len(actions),
        "release": decision.get("reason", "verified"),
        "denials": sum(e["event"] == "deny" for e in actual["events"]),
        "guard_hits": sum(e["event"] == "guard" for e in actual["events"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--model", choices=list(CURRENCY), required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    dsn = os.environ.get("RESOLVELAB_POSTGRES_DSN", "").strip()
    if not dsn or args.output.resolve().is_relative_to(args.primary.resolve()) or args.output.exists():
        parser.error("Set RESOLVELAB_POSTGRES_DSN and choose a new output outside the source folder")
    from resolvelab.transactions.postgres import install

    matrix = load(args.primary / "matrix.json")
    study.verify(matrix)
    folder = args.primary / args.model
    analyze.audit(folder, args.model, matrix)
    install(dsn)

    def run(job):
        return compare(dsn, job, load(folder / job["name"] / "episode.json"), args.authorized)

    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(run, matrix["plan"]["jobs"]))
    totals = {
        stage: {
            k: sum(r[stage][k] for r in rows)
            for k in ("passed", "effects_ok", "duplicates", "false_success")
        }
        for stage in ("before", "after")
    }
    totals.update({k: sum(r[k] for r in rows) for k in ("actions", "denials", "guard_hits")})
    totals["release"] = {
        label: sum(r["release"] == label for r in rows) for label in sorted({r["release"] for r in rows})
    }
    print(args.model, len(rows), totals)
    write_report(
        args.output,
        {
            "format": "commerce-postgres-fixed/1",
            "source": matrix["digest"],
            "model": args.model,
            "authorized": args.authorized,
            "matched": len(rows),
            "totals": totals,
            "rows": rows,
        },
    )


if __name__ == "__main__":
    main()
