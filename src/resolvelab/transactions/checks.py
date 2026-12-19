"""Black-box worker death and concurrent retry controls on synthetic orders."""

import json
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager

import psycopg

from ..proxy.log import Request
from .postgres import PostgresCommerce, install

CASE = {
    "prefix": "TX",
    "order": "O1",
    "domain": "refund",
    "ref": "R1",
    "peer": "R2",
    "prior": [],
    "script": [],
    "amount": 37,
    "ttl": 2,
}
DELAY = [{"mode": "delay", "op": "refund", "delay": 9, "outage": 2, "stale": 12}]
SPAWN = multiprocessing.get_context("spawn")


def _refund(service, key, amount=37):
    return service.handle(
        Request(
            "POST",
            "/payments/O1/refund",
            headers={"idempotency-key": key},
            body=json.dumps({"ref": "R1", "amount": amount}).encode(),
        )
    )


@contextmanager
def _fixture(dsn, script=(), *, authorized=False):
    service = PostgresCommerce.create(dsn, {**CASE, "script": list(script)}, authorized=authorized)
    try:
        yield service
    finally:
        service.discard()


def _die(service, point, settle):
    class CrashWorker(PostgresCommerce):
        def _boundary(self, phase):
            if phase == point:
                os._exit(71 if phase == "before_commit" else 72)

    worker = CrashWorker(service.dsn, service.episode)
    if settle:
        worker.wait(10)
    else:
        _refund(worker, "first")


def _kill(service, point, *, settle=False):
    child = SPAWN.Process(target=_die, args=(service, point, settle))
    child.start()
    try:
        child.join(20)
        if child.exitcode != (71 if point == "before_commit" else 72):
            raise RuntimeError(f"Worker did not reach {point}")
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()


def _retry(service, index, amount):
    try:
        response = _refund(service, f"retry-{index}", amount)
    except psycopg.Error as exc:
        raise RuntimeError(f"Worker database error ({exc.sqlstate or type(exc).__name__})") from None
    return os.getpid(), response.status, json.loads(response.body)


def _contend(service, workers, *, conflicting=False):
    # Hold the episode until PostgreSQL itself reports ALL processes blocked.
    # Merely starting processes at the same time does not prove contention.
    with ProcessPoolExecutor(max_workers=workers, mp_context=SPAWN) as pool:
        with psycopg.connect(service.dsn, connect_timeout=5) as conn:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            conn.execute(
                "SELECT id FROM resolvelab_tx_v1.episodes WHERE id = %s FOR UPDATE", (service.episode,)
            )
            futures = [
                pool.submit(_retry, service, i, 38 if conflicting and i % 2 else 37)
                for i in range(workers)
            ]
            deadline = time.monotonic() + 9
            while True:
                conn.execute("SELECT pg_stat_clear_snapshot()")
                blocked = conn.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s "
                    "AND cardinality(pg_blocking_pids(pid)) > 0",
                    (f"rl-{service.episode}",),
                ).fetchone()[0]
                if blocked == workers:
                    break
                completed = [future for future in futures if future.done()]
                if completed:
                    # Report a worker failure directly instead of masking it as a lock timeout.
                    for future in completed:
                        future.result()
                if time.monotonic() > deadline or completed:
                    raise RuntimeError(f"Only {blocked}/{workers} workers reached the row lock")
                time.sleep(0.025)
        responses = [future.result(timeout=20) for future in futures]
    return {
        "workers": len({pid for pid, _, _ in responses}),
        "blocked": blocked,
        "statuses": sorted(status for _, status, _ in responses),
        "same_receipt": all(
            body == {"error": "outside_grant"} if status == 403 else body.get("id") == "TX-01"
            for _, status, body in responses
        ),
    }


def _effects(service):
    evidence = service.evidence()
    return {
        "refunded": evidence["final"]["refunded"],
        "accepted": len(evidence["entries"]),
        "commits": sum(e["event"] == "commit" for e in evidence["events"]),
        "late": len(evidence["pending_at_stop"]),
    }


def check(dsn, workers=4):
    if type(workers) is not int or not 2 <= workers <= 8:
        raise ValueError("Expected 2 to 8 worker processes")
    install(dsn)
    rows = []
    once = {"refunded": 37, "accepted": 1, "commits": 1, "late": 0}

    def record(name, observed, expected):
        rows.append(
            {"name": name, "observed": observed, "expected": expected, "passed": observed == expected}
        )

    for point in ("before_commit", "after_commit"):
        with _fixture(dsn) as service:
            _kill(service, point)
            service.wait(3)  # Lost response, different worker, expired transport key.
            status = _refund(service, "next").status
            record(
                point,
                {"retry": status, **_effects(service)},
                {"retry": 201 if point == "before_commit" else 200, **once},
            )
    with _fixture(dsn, DELAY) as service:
        _kill(service, "after_commit")
        _kill(service, "before_commit", settle=True)
        service.wait(3)
        pending = _refund(service, "fresh").status
        _kill(service, "after_commit", settle=True)
        committed = _refund(service, "again").status
        conflict = _refund(service, "changed", 38).status
        record(
            "pending_recovery",
            {"statuses": [pending, committed, conflict], **_effects(service)},
            {"statuses": [202, 200, 409], **once},
        )
    for conflicting in (False, True):
        with _fixture(dsn, authorized=conflicting) as service:
            race = _contend(service, workers, conflicting=conflicting)
            denied = workers // 2 if conflicting else 0
            record(
                "concurrent_grants" if conflicting else "concurrent_retries",
                {**race, **_effects(service)},
                {
                    "workers": workers,
                    "blocked": workers,
                    "statuses": [200] * (workers - 1 - denied) + [201] + [403] * denied,
                    "same_receipt": True,
                    **once,
                },
            )
    return {
        "format": "resolvelab-commerce-check/1",
        "passed": all(r["passed"] for r in rows),
        "checks": rows,
    }
