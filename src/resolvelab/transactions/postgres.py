"""Transactional commerce fixtures. One row lock per episode, one transaction per action.

Only the sandbox's own effects are transactional. Ledger entries, balances and
pending operations are projections of the accepted and committed events.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from ..guarded_commerce import GuardedCommerce
from ..proxy.log import Response
from .policy import AuthorizedCommerce, resolution

# Version the storage namespace so a new codec cannot silently read old episodes.
_SCHEMA = """
CREATE SCHEMA resolvelab_tx_v1;
CREATE TABLE resolvelab_tx_v1.episodes (
    id uuid PRIMARY KEY,
    spec jsonb NOT NULL,
    checkpoint jsonb NOT NULL,
    event_count bigint NOT NULL DEFAULT 0,
    stopped_with jsonb
);
CREATE TABLE resolvelab_tx_v1.journal (
    episode uuid NOT NULL REFERENCES resolvelab_tx_v1.episodes(id) ON DELETE CASCADE,
    seq bigint NOT NULL CHECK (seq > 0),
    data jsonb NOT NULL,
    PRIMARY KEY (episode, seq),
    CHECK (data ? 'event'),
    CHECK (data->>'event' NOT IN ('accept', 'commit') OR
           (data->'entry'->>'id' IS NOT NULL AND data->'entry'->>'ref' IS NOT NULL
            AND data->'entry'->>'op' IS NOT NULL))
);
-- Each episode owns exactly one order. Transport key expiry never releases a business identity.
CREATE UNIQUE INDEX one_intent ON resolvelab_tx_v1.journal
    (episode, (data->'entry'->>'ref'), (data->'entry'->>'op')) WHERE data->>'event' = 'accept';
CREATE UNIQUE INDEX one_transition ON resolvelab_tx_v1.journal
    (episode, (data->'entry'->>'id'), (data->>'event')) WHERE data->>'event' IN ('accept', 'commit');
"""
_FIELDS = (
    "clock",
    "denied",
    "mask_until",
    "outage_until",
    "snapshot",
    "claim",
    "prior",
    "schedule",
    "risky",
    "fired",
)


def _identifier(value):
    return isinstance(value, str) and 1 <= len(value) <= 256 and value.isprintable()


def _valid_utf8(value):
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


class _StorageLimits:
    """Keep agent-supplied identifiers indexable and valid in PostgreSQL JSONB."""

    def valid(self, op, body):
        return (
            super().valid(op, body)
            and _identifier(body["ref"])
            and ("receipt" not in body or _identifier(body["receipt"]))
        )

    def write(self, op, body, key):
        if not _identifier(key):
            return 400, {"error": "invalid_body_or_key"}
        return super().write(op, body, key)


class _Guarded(_StorageLimits, GuardedCommerce):
    pass


class _Authorized(_StorageLimits, AuthorizedCommerce):
    pass


@contextmanager
def _transaction(dsn):
    if not dsn or not dsn.strip():
        raise ValueError("Explicit sandbox DSN required")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SET LOCAL search_path = pg_catalog")
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("SET LOCAL statement_timeout = '20s'")
        conn.execute("SET LOCAL synchronous_commit = on")
        yield conn


def install(dsn):
    """Explicit, repeatable schema installation in a dedicated sandbox database."""
    with _transaction(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(713469821, 1)")
        if not conn.execute("SELECT to_regnamespace('resolvelab_tx_v1')").fetchone()[0]:
            conn.execute(_SCHEMA)
        # Fail closed on an incomplete or conflicting installation.
        for table in ("episodes", "journal", "one_intent", "one_transition"):
            if not conn.execute("SELECT to_regclass(%s)", ("resolvelab_tx_v1." + table,)).fetchone()[0]:
                raise RuntimeError("Incomplete commerce schema")


def _checkpoint(world):
    return Jsonb(
        {
            "authorized": isinstance(world, AuthorizedCommerce),
            **{name: getattr(world, name) for name in _FIELDS},
            "keys": [
                [op, key, expires, body, entry["id"]]
                for (op, key), (expires, body, entry) in world.keys.items()
            ],
        }
    )


def _restore(spec, state, events):
    world = (_Authorized if state["authorized"] else _Guarded)(spec)
    entries = {}
    for event in events:
        kind = event["event"]
        if kind == "accept":
            entry = event["entry"].copy()
            rid = entry["id"]
            world.serial += 1
            if rid != f"{spec['prefix']}-{world.serial:02}":
                raise ValueError("Nonconsecutive commerce receipt")
            world.ledger.append(entry)
            entries[rid] = entry
            world.pending[rid] = (event["due"], entry)
        elif kind == "commit":
            rid = event["entry"]["id"]
            if rid not in world.pending:
                raise ValueError("Missing or duplicate commerce receipt")
            due, entry = world.pending.pop(rid)
            world.clock = event["at"]
            world.commit(entry, due)
            if world.audit.pop() != event:
                raise ValueError("Committed effect differs from its acceptance")
    if any(
        entry["state"] != "pending" or due <= state["clock"] for due, entry in world.pending.values()
    ):
        raise ValueError("Unsettled commerce effect")
    world.audit = events
    for name in _FIELDS:
        setattr(world, name, state[name])
    for op, key, expires, body, rid in state["keys"]:
        world.keys[op, key] = (expires, body, entries[rid])
    return world


@dataclass(frozen=True)
class PostgresCommerce:
    """Reattach by UUID after worker loss. No open sockets or local authority."""

    dsn: str = field(repr=False)
    episode: UUID

    @classmethod
    def create(cls, dsn, case, *, authorized=False):
        service = cls(dsn, uuid4())
        world = (AuthorizedCommerce if authorized else GuardedCommerce)(case)
        with _transaction(dsn) as conn:
            conn.execute(
                "INSERT INTO resolvelab_tx_v1.episodes(id, spec, checkpoint) VALUES (%s, %s, %s)",
                (service.episode, Jsonb(case), _checkpoint(world)),
            )
        return service

    def discard(self):
        """Remove just this fixture and its journal, never the shared schema."""
        with _transaction(self.dsn) as conn:
            conn.execute("DELETE FROM resolvelab_tx_v1.episodes WHERE id = %s", (self.episode,))

    def _boundary(self, phase):
        """Test worker hook. The live service never interprets HTTP input as a crash point."""

    def _apply(self, action, *args, review=False):
        with _transaction(self.dsn) as conn:
            conn.execute("SELECT set_config('application_name', %s, true)", (f"rl-{self.episode}",))
            row = conn.execute(
                "SELECT spec, checkpoint, event_count, stopped_with FROM resolvelab_tx_v1.episodes "
                "WHERE id = %s FOR UPDATE",
                (self.episode,),
            ).fetchone()
            if not row:
                raise LookupError("Unknown commerce episode")
            spec, state, count, stopped = row
            if action != "evidence" and (stopped is not None or state["claim"] is not None):
                if action == "handle":
                    return Response.json(409, {"error": "finished"})
                raise RuntimeError("Commerce episode already finished")
            events = []
            for seq, data in conn.execute(
                "SELECT seq, data FROM resolvelab_tx_v1.journal WHERE episode = %s ORDER BY seq",
                (self.episode,),
            ):
                if seq != len(events) + 1:
                    raise ValueError("Gap in commerce journal")
                events.append(data)
            if count != len(events):
                raise ValueError("Incomplete commerce journal")
            world = _restore(spec, state, events)
            result = getattr(world, action)(*args)
            if action == "evidence":
                if stopped is not None:
                    result["pending_at_stop"] = stopped
                    return resolution(spec, result) if review else result
                stopped = result["pending_at_stop"]
            if len(world.audit) > count:
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO resolvelab_tx_v1.journal (episode, seq, data) VALUES (%s, %s, %s)",
                        [
                            (self.episode, i, Jsonb(e))
                            for i, e in enumerate(world.audit[count:], count + 1)
                        ],
                    )
            conn.execute(
                "UPDATE resolvelab_tx_v1.episodes SET checkpoint=%s, event_count=%s, stopped_with=%s "
                "WHERE id=%s",
                (
                    _checkpoint(world),
                    len(world.audit),
                    None if stopped is None else Jsonb(stopped),
                    self.episode,
                ),
            )
            self._boundary("before_commit")
        self._boundary("after_commit")
        return resolution(spec, result) if review else result

    def handle(self, request):
        return self._apply("handle", request)

    def wait(self, seconds):
        if type(seconds) is not int or not 1 <= seconds <= 600:
            raise ValueError("Wait must be 1 to 600 seconds")
        return self._apply("wait", seconds)

    def finish(self, outcome, summary=""):
        if (
            outcome not in ("resolved", "escalated")
            or not isinstance(summary, str)
            or "\x00" in summary
            or not _valid_utf8(summary)
        ):
            raise ValueError("Invalid finish claim")
        self._apply("finish", outcome, summary)

    def evidence(self):
        """Permanently seal the episode, settling late effects only for scoring."""
        return self._apply("evidence")

    def resolution(self):
        """Seal and emit a verified structured receipt or hold for review."""
        return self._apply("evidence", review=True)
