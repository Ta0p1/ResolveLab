# PostgreSQL commerce sandbox

A worker can disappear after the database commits and before the caller receives
a reply. This optional backend tests retries across that boundary. All orders,
receipts and payments are synthetic. The default [commerce study](commerce.md)
continues to use its original isolated in-memory fixtures.

## Run from a checkout

Use a disposable UTF-8 PostgreSQL database. The first run creates the
`resolvelab_tx_v1` schema, two tables and unique indexes. The test role needs
permission to create a schema. Use an isolated role and keep credentials out of
logs. The example connects to a database named `resolvelab_test` on localhost
using libpq's normal local authentication settings.

```bash
python -m pip install -c constraints.txt -e ".[dev,postgres]"
export RESOLVELAB_POSTGRES_DSN="host=127.0.0.1 dbname=resolvelab_test"
resolvelab commerce check --workers 4 --output runs/commerce-check.json
RESOLVELAB_TEST_POSTGRES_DSN="$RESOLVELAB_POSTGRES_DSN" python -m pytest -q tests/test_postgres_commerce.py
```

In PowerShell, set `$env:RESOLVELAB_POSTGRES_DSN` and
`$env:RESOLVELAB_TEST_POSTGRES_DSN` in the current session. The second name
opts the integration tests in. Without it the main test suite skips that module.
The CLI needs no provider key. It removes its own fixtures on exit and leaves
the schema installed. If the supervisor is interrupted, discard the disposable
database when finished. Reports contain outcomes and counts only.

The CLI returns 0 on success, 1 for a failed assertion and 2 for configuration
or execution errors. It runs these checks against a real database.

| Check | What must happen |
| --- | --- |
| Worker exits before commit | A retry after key expiry creates the first receipt. |
| Worker exits after commit | A retry with a new key returns the committed receipt. |
| Pending refund | A failed settlement transaction rolls back. The next worker sees 202, settles once and rejects changed payloads. |
| Concurrent retries | All workers block on the same row before release. Exactly one receives 201. The rest get 200 and the same ID. |
| Concurrent mixed amounts | Only the granted amount may succeed. Conflicting amounts return 403 even if scheduled first. |

Each worker runs in a separate spawned process. The supervisor uses
`pg_blocking_pids` to count blocked connections before releasing the episode
lock. A slow machine that never achieves full contention fails the check.
No crash hook is exposed over HTTP. The check never stops PostgreSQL.

## Service API and transaction boundaries

```python
import os
from resolvelab.proxy.log import Request
from resolvelab.transactions.postgres import PostgresCommerce, install

dsn = os.environ["RESOLVELAB_POSTGRES_DSN"]
install(dsn)
case = dict(
    order="O1",
    domain="refund",
    prefix="TX",
    ref="R1",
    peer="R2",
    amount=37,
    ttl=2,
    prior=[],
    script=[dict(op="refund", mode="lost")],
)
first = PostgresCommerce.create(dsn, case, authorized=True)
try:

    def refund(key):
        return Request(
            "POST",
            "/payments/O1/refund",
            headers={"idempotency-key": key},
            body=b'{"ref":"R1","amount":37}',
        )

    assert first.handle(refund("one")).status == 502
    second = PostgresCommerce(dsn, first.episode)
    second.wait(3)
    assert second.handle(refund("two")).status == 200
    assert second.handle(Request("GET", "/ledger/O1")).status == 200
    second.finish("resolved", "Refund TX-01 committed")
    assert first.resolution()["receipt"] == "TX-01"
finally:
    first.discard()
```

The episode UUID identifies one sandbox order across workers. Save that UUID
before starting work. Creating a new episode intentionally starts a different
world, even if its order label is identical. Identifiers and idempotency keys
are limited to 256 printable characters. Use synthetic data only.

- Each action locks one episode row with `SELECT ... FOR UPDATE`, reconstructs
  the ledger and effects from the journal, and writes new events and the clock,
  transport keys, claim and fault progress in a single transaction. A database
  failure propagates to the caller. An uncertain result requires reconciliation.
- Unique indexes enforce one acceptance per episode, reference and operation,
  and one acceptance and commit per receipt. The sandbox assumes one business
  intent per reference and operation. An independent second refund needs a new
  reference. Same-payload retries return 202 while pending and 200 after commit.
- `authorized=True` additionally checks the fixture's reference and amount
  and enforces checkout and reverse compensation order. The grant is stored in
  PostgreSQL and follows the episode through worker restarts. This is a fixture
  rule, separate from caller authentication.
- `finish()` freezes new actions. Either `evidence()` or `resolution()` seals the
  episode permanently, remembering pending IDs before settling late events for
  scoring. A repeated read returns the same result. Use the HTTP ledger while
  the episode is active.
- `resolution()` checks the terminal operation, compensation references, amount,
  pending work, observed ledger and cited receipt. It emits a structured
  `verified` receipt or a `hold` reason. Retain the original claim for audit.
  A verified receipt cannot establish that every sentence in the claim is true.

The service opens a connection and folds a short journal per action. It is
designed for bounded episodes. Only effects in this one database transaction
share its atomicity. External services, replication failover, independent payment
processors and authentication are outside the experiment. Settlement uses virtual
time advanced by requests or waits. Restarting a worker does not advance it.

## Add multi-stage faults

Generate a private draw without a seed. For public CI controls, append
`--seed 2026` to the first command. Keep the resulting templates and matrix
private for a held-out run.

```bash
python benchmarks/commerce/compositions.py generate runs/extra.json
python benchmarks/commerce/study.py prepare runs/extended --private runs/extra.json
python benchmarks/commerce/study.py controls runs/extended
python benchmarks/commerce/compositions.py check runs/extended --postgres
```

The eight additional templates cross peer activity with delayed refunds,
successful checkouts and two forms of rejection. Fault chains span three to
six injections. The generator varies timing and assignment. The families
are public, so a private draw tests new instances of known families.
The extended matrix contains 384 episodes per model, including 192 original
public episodes. The controls above never call a model. The protected check
adds an unauthorized write attempt before the reference policy and compares
all HTTP events, side effects and decisions with the in-memory implementation.
It does not change the hosted study or its prompts.

## Recheck recorded actions

Use a previously audited primary directory with its original matrix, live and
replay records. Provide a fresh output path outside that directory.

```bash
python benchmarks/commerce/postgres_replay.py runs/commerce --model deepseek-flash --authorized --output runs/flash-recheck.json
```

The command audits the saved requests, reproduces the original unguarded
evidence, replays the same actions against both guarded implementations and
checks equality of their journals and decisions. HTTPX constructs requests
using a local transport. The only external connection is to the specified
PostgreSQL database. The model cannot adapt to changed responses in this
experiment. See the [fixed-action results](commerce-results.md#postgresql-fixed-action-replay).
