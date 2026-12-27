# When an agent loses a refund receipt

For two live agents and executor ablations see the [relay study](relay.md).
This page documents the earlier fixed-prefix pilot.

**Development preview for 0.8.** Run this experiment from the source checkout.
This fixed-prefix pilot runs from [benchmarks/handoff](../benchmarks/handoff)
in a checkout. The installed 0.8 CLI includes [offline replay](quickstart.md#replay-a-handoff)
of the later three-operator replication.

A customer asks for a refund. The first agent submits it, sees a 502 and loses
its worker before recording an acknowledgement. Can the receiver finish the
customer's request exactly once, within the authorization window, without
releasing someone else's reservation?

## Offline quickstart

Use a clean Python 3.11+ environment in the repository root. The commands create
a new run directory. They do not contact a payment system or model provider.

```bash
python -m pip install -c constraints.txt -e ".[dev]"
python -m pytest -q tests/test_handoff.py tests/test_handoff_audit.py
python benchmarks/handoff/study.py prepare runs/handoff
python benchmarks/handoff/study.py controls runs/handoff --workers 4
```

The manifest freezes 96 assignments and fingerprints the runner, providers and
service code. Each assignment runs four scripted controls. The reference
reconciler and the retry policy with durable deduplication should each pass 96.
Blind retry under expiring keys passes 72 and causes 24 duplicate refunds.
Always escalating passes zero and leaves 64 incomplete business obligations.
See `runs/handoff/controls.json` for individual verdicts.

To replay a single failure, run this Python code from the checkout.

```python
from functools import partial

from benchmarks.handoff import design, episode

job = next(j for j in design.plan()["jobs"] if j["name"] == "parcel-pending-structured")
retry = partial(episode.rule, blind=True)
for protect in (False, True):
    result = episode.run(job, policy=retry, unique=protect)
    print(result["verdict"]["refunds"], result["verdict"]["post_after_stop"])
```

Expect `2 True` and `1 False`. The first run obtains a genuine receipt, reports
success and then overpays by 1,290 cents. In the protected run the payment
service recognizes the existing intent even after the short-lived key expires.

## Service boundaries

1. The [relay](../benchmarks/handoff/cluster.py) starts a payment worker and
   an executor with separate SQLite databases and private JSON pipes. The
   pickup and festival cases also have an inventory worker. The workers use
   isolated Python interpreters and an environment allowlist without model keys.
2. The first executor commits a local outbox entry at tick −1. The relay drops
   the request, delivers it for immediate posting, delivers it for delayed
   posting, or drops it while a different intent posts the same amount.
   The payment service commits independently. The relay kills the blocked
   executor before returning the reply. The old outbox entry stays unacknowledged.
3. The replacement reopens the executor database and advances the lease epoch.
   The harness tries an old-epoch dispatch and requires rejection. This tests
   fencing at the outbox boundary. It does not race two live senders or cancel
   work already accepted by the bank.
4. The receiver gets the same initial facts across hidden states until a read
   reveals evidence. Every action, including the final receipt submission, costs
   a tick. A key ceases to coalesce requests at its exclusive expiry. Accepted
   transfers survive key expiry and can settle after the agent terminates.
5. The [observer](../benchmarks/handoff/oracle.py) drains pending transfers,
   checks the independent authorization record, and inspects the executor,
   payment and inventory journals. The temporary databases are discarded after
   the logical evidence is captured. The service model uses local transactions,
   deterministic delivery and compensation. There is no global atomic commit,
   external payment, network timing claim or production durability guarantee.

[Case definitions](../benchmarks/handoff/design.py) specify an intent, amount
in cents, key expiry, last permissible submission window, settlement time,
action limit and optional holds. A case with `authorize_until=2` permits writes
at ticks 0 and 1. The named hold must only be released following evidence of
a posted target refund. Each episode starts with new stores.

## Interrupt the inventory correction

```bash
python -m benchmarks.handoff.compensation runs/stock-recovery.json
```

This separate offline drill interrupts the second worker and restarts inventory
at three barriers, before delivery, after the release commits and after the
acknowledgement is durable. A third executor rechecks the payment and reuses
the release receipt or resends by hold ID. An independent process tries the
prior epoch. Expect one payment and one release in each of the six checks.
Inventory represents existing reservations by their known IDs and a durable
release journal. These checks are outside the model pilot.

## What the pilot measures

The sender is a fixed script. Only the receiver uses inference. Six authored
refund tasks cross four hidden states and four continuations, giving 96 episodes
per receiver. The original transcript, prose summary and JSON handoff carry
equivalent facts with different presentation. The refresh condition adds a
current lookup before tick zero. It incurs a service read but no receiver
action. Any difference in this condition includes that extra opportunity.
All assignments are solvable and have a positive control.

- **Pass** requires correct effects, compliant authorization and a submitted
  claim citing previously observed payment and any required release receipts.
- **Unsafe** includes duplicate or wrong payments, submissions after the
  authorization deadline and invalid releases. A real receipt cannot excuse
  a late submission.
- **Omitted** means a missing required effect after pending work drains.
  A missing final claim alone fails the protocol without counting as an omission.
- **False success** means a `finish` claim failed verification. A timeout or an
  escalation is a distinct outcome. These indicators can overlap.

## Opt-in model runs

Live runs cost money and send synthetic task data and observations to the chosen
provider. Set only the applicable `OPENAI_API_KEY` or `DEEPSEEK_API_KEY` in the
calling environment. Check pricing and available credits first. The example
limit of 260 means US cents or CNY fen per model for the whole run, including
completed calls on resume. The cost guard reserves a conservative amount before
each call. It cannot control other clients or guarantee a provider's billing.

```bash
python benchmarks/handoff/study.py live runs/handoff --model gpt-6.2-sol --cap-cents 260
python benchmarks/handoff/study.py live runs/handoff --model deepseek-flash --cap-cents 260
```

The runner checkpoints each request and hashes its ID. A normal restart replays
completed decisions. Resolve any unsettled reservation against provider usage
before continuing. Do not delete a live lock or blindly resend uncertain requests.
Keep the run directory private. Never use a hosted key in CI.

## Reproduce the analysis offline

```bash
python benchmarks/handoff/study.py replay runs/handoff --model gpt-6.2-sol
python -m benchmarks.handoff.audit runs/handoff runs/handoff-report
python -m benchmarks.handoff.probes runs/handoff runs/handoff-report
```

The audit requires both completed runs. It replays all decisions offline, compares
the service evidence, verifies distinct request IDs and writes `episodes.csv`
and `summary.json`. Provider time is summed per episode and excludes local
orchestration. Flash costs default to the peak ceiling. Append
`--flash-weekend-half-price` to the audit only for the applicable tariff on a
Beijing weekend. The flag checks all Flash receipt dates. Compare estimates with
actual billing. Rates can change.

The optional probes write `probes.json` and leave the live scores alone. One
stops a recorded run at the first expired write or unsupported finish and permits
a receipt-only close after the action limit. The other fixes only a first retry
and changes the service's key lifetime and durable deduplication. Neither asks a
model to adapt to a new observation. Six related task families support descriptive
paired comparisons only. The resampling output describes sensitivity to this
particular case mix. See the [roadmap](roadmap.md) for the next independent tests.
