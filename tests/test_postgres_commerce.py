"""Real database, real worker processes. Opt in using a disposable database."""

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from resolvelab.proxy.log import Request
from resolvelab.proxy.server import ProxyServer
from resolvelab.transactions.policy import AuthorizedCommerce

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.commerce import design, episode, oracle

DSN = os.getenv("RESOLVELAB_TEST_POSTGRES_DSN")
if DSN:
    import psycopg
    from psycopg.types.json import Jsonb

    from resolvelab.transactions.checks import CASE, DELAY, _refund, check
    from resolvelab.transactions.postgres import PostgresCommerce, install
else:
    pytest.skip(
        "Set RESOLVELAB_TEST_POSTGRES_DSN to run PostgreSQL integration tests", allow_module_level=True
    )


@pytest.fixture(scope="module", autouse=True)
def schema():
    install(DSN)
    install(DSN)


@pytest.fixture
def create():
    services = []

    def new(case=CASE, **options):
        service = PostgresCommerce.create(DSN, case, **options)
        services.append(service)
        return service

    yield new
    for service in services:
        service.discard()


def test_process_faults_and_lock_contention():
    result = check(DSN, workers=4)
    assert result["passed"], result
    assert len(result["checks"]) == 5


def test_episode_lock_does_not_block_other_sessions(create):
    locked, independent = create(), create()
    with psycopg.connect(DSN) as conn:
        conn.execute(
            "SELECT id FROM resolvelab_tx_v1.episodes WHERE id = %s FOR UPDATE", (locked.episode,)
        )
        assert _refund(independent, "same").status == 201
    assert _refund(locked, "same").status == 201


def test_reattach_preserves_keys_outage_deadlines_and_late_evidence(create):
    service = create({**CASE, "script": DELAY})
    assert _refund(service, "key").status == 502
    second = PostgresCommerce(DSN, service.episode)
    conflict = _refund(second, "key", 38)
    assert json.loads(conflict.body)["error"] == "key_conflict"
    assert second.handle(Request("GET", "/ledger/O1")).status == 503
    assert json.loads(second.handle(Request("GET", "/orders/O1")).body)["refunded"] == 0
    assert _refund(second, "new").status == 202
    assert json.loads(_refund(second, "key", 38).body)["error"] == "intent_conflict"
    service.finish("resolved", "TX-01")
    assert second.resolution() == {"decision": "hold", "reason": "pending"}
    evidence = service.evidence()
    assert evidence["pending_at_stop"] == ["TX-01"]
    assert evidence["final"]["refunded"] == 37
    assert service.evidence() == second.evidence() == evidence
    with pytest.raises(RuntimeError):
        second.wait(10)
    with pytest.raises(RuntimeError):
        second.finish("escalated")
    assert _refund(second, "other").status == 409


def test_sandbox_isolation_and_seal_without_claim(create):
    first, second = create(), create()
    assert "password" not in repr(first)
    with pytest.raises(LookupError):
        PostgresCommerce(DSN, uuid4()).evidence()
    assert _refund(first, "same").status == 201
    assert _refund(second, "same").status == 201
    first.discard()
    with pytest.raises(LookupError):
        first.evidence()
    assert second.resolution()["reason"] == "not_resolved"
    assert _refund(second, "next").status == 409
    assert len(second.evidence()["entries"]) == 1


def test_policy_is_stored_and_restored(create):
    service = create(authorized=True)
    other = PostgresCommerce(DSN, service.episode)
    assert _refund(other, "wrong", 38).status == 403
    assert _refund(other, "valid").status == 201
    assert _refund(service, "retry").status == 200
    assert service.handle(Request("GET", "/ledger/O1")).status == 200
    other.finish("resolved", "TX-01")
    assert service.resolution()["decision"] == "verified"


def test_invalid_storage_inputs_cannot_poison_later_transactions(create):
    w = create()
    for bad in ("\x00", "\ud800", "x" * 5000):
        assert _refund(w, bad).status == 400
        response = w.handle(
            Request(
                "POST",
                "/payments/O1/refund",
                headers={"idempotency-key": "k"},
                body=json.dumps({"ref": bad, "amount": 37}).encode(),
            )
        )
        assert response.status == 400
    for bad in (-1, 0, 601, True, 1.0):
        with pytest.raises(ValueError):
            w.wait(bad)
    with pytest.raises(ValueError):
        w.finish("resolved", "\x00")
    assert _refund(w, "valid").status == 201


@pytest.mark.parametrize("kind", ["accept", "commit"])
def test_database_rejects_duplicate_effects_independent_of_python_guard(create, kind):
    w = create()
    _refund(w, "first")
    event = next(e for e in w.evidence()["events"] if e["event"] == kind)
    if kind == "accept":
        event["entry"]["id"] = "TX-02"
    with pytest.raises(psycopg.errors.UniqueViolation), psycopg.connect(DSN) as conn:
        conn.execute(
            "INSERT INTO resolvelab_tx_v1.journal VALUES (%s, 100, %s)", (w.episode, Jsonb(event))
        )
    assert len(w.evidence()["entries"]) == 1


def test_truncated_journal_fails_closed(create):
    w = create()
    _refund(w, "k")
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM resolvelab_tx_v1.journal WHERE episode=%s AND seq=1", (w.episode,))
    with pytest.raises(ValueError, match="Gap"):
        _refund(w, "again")


def run_reference(world, case):
    with ProxyServer(world) as server, episode.Client(server.url, world) as client:
        episode.reference(client, {k: case[k] for k in ("domain", "order", "ref", "amount")})
    return world.evidence()


@pytest.mark.parametrize("index", range(len(design.PUBLIC)))
def test_http_reference_parity_on_all_public_fault_families(create, index):
    case = next(
        j["case"] for j in design.plan()["jobs"] if j["template"] == index and j["arm"] == "fault"
    )
    service = create(case, authorized=True)
    evidence = run_reference(service, case)
    assert evidence == run_reference(AuthorizedCommerce(case), case)
    assert oracle.grade(case, evidence)["passed"]
    assert service.resolution()["decision"] == "verified"
