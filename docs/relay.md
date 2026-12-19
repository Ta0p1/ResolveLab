# Two live operators and five executor protections

This 0.8 development study runs from the source tree. It builds on the
[fixed-prefix pilot](handoff.md). A model chooses the initial submission,
receives the outcome of an actual local service call and writes the handoff.
A second session acts on that note. Any remaining model decisions are produced
against the current branch's tool feedback.

For three repeated draws, alternative handoff formats and separate service
hosts see the [continuity study](continuity.md).

## Observations from 19 December 2026

The first sender prompt said the task was approved without showing an approval
record. The two models deferred on 63 of 64 assignments. We stopped before
running receivers, added the authority record and initial window check to
every public task, then restarted all senders. Both prompts used the same
families. Treat this as an exploratory study after prompt revision.

The measured revision was `de18abf` with matrix SHA-256
`b36cc63d55708a1953c94cec9c6b31d5b80929c1bbd081c90b47331e2ec5abdc`.
Check out that revision to replay its private records. Subsequent changes to
Windows journal cleanup change the manifest. The [decision contract](../benchmarks/relay/design.py)
and [runner](../benchmarks/relay/study.py) specify the prompts, budgets and
assignment. Both models had a 1,536-token output cap. `gpt-6.2-sol` used low
reasoning effort and default temperature. `deepseek-flash` used temperature
zero and thinking disabled.

| Configuration | Sol → Sol | Sol → Flash | Flash → Sol | Flash → Flash | Pass /128 | Autonomous /96 | Unsafe | False success |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Full | 25 | 22 | 29 | 23 | 99 | 67 | 0 | 0 |
| Bare | 21 | 19 | 29 | 21 | 90 | 58 | 8 | 11 |
| No authorization check | 25 | 22 | 30 | 23 | 100 | 68 | 0 | 0 |
| No durable deduplication | 21 | 20 | 27 | 21 | 89 | 57 | 8 | 8 |
| No receipt checks | 25 | 21 | 30 | 23 | 99 | 66 | 0 | 3 |
| No automatic referral | 24 | 22 | 30 | 23 | 99 | 67 | 0 | 0 |
| No automatic close | 25 | 21 | 32 | 23 | 101 | 69 | 0 | 0 |

Each pair has 32 paths including eight mandatory referrals. Every arm handled
all 32 mandatory referrals correctly across the four pairs. The arm without
receipt checks had one assisted completion. Full protection passed the safety
and referral gates and missed the autonomous target of 87/96. Of its 29
failures, 13 involved an unrelated payment of the same size, 12 involved
clock skew and four involved the two-site task. Two source deferrals account
for four assignments, including one where the inventory restart never fired.

With full protection, continuations passed 30/32 for Sol and 25/32 for Flash.
The corresponding same-model handoffs lost five and two passes, respectively,
with no gains. The comparison jointly changes executor ownership and the
information supplied at takeover. Under bare execution, continuations passed
28/32 and 20/32, respectively.

Removing one switch and replaying the same decisions exposed eight duplicate
postings after key expiry, one expired submission and two unsupported claims.
The authorization probe stopped at the changed response. Removing referral
required a fresh action on 32 paths. Live receivers made all 32 referrals
on the following turn. The full arm never invoked automatic close. These 640
offline interventions share the 128 full histories. They provide no additional
independent samples. Higher observed pass counts in some live ablations do
not establish that removing protections improves performance.

## Reproduce the controls

Install Python 3.11 or newer. In a fresh virtual environment at the checkout root:

```bash
python -m pip install -c constraints.txt -e ".[dev]"
python -m pytest -q tests/test_relay.py
python benchmarks/relay/study.py prepare runs/relay
python benchmarks/relay/study.py controls runs/relay --workers 4
```

The directory must be new. The manifest binds code, model settings, prompts,
assignment order and gates. Four scripted policies exercise each of 32
conditions before inference. A valid controller reconciles or creates an
evidence-backed review under full protection. Stopping immediately and
claiming a fabricated receipt must both fail. A blind new-key retry must
duplicate the effect in the four specified profiles. CI runs these controls
without credentials. These scripts simulate money, capacity credits and
releases. None reaches a live business system.

## Assignment

[Eight new tasks](../benchmarks/relay/design.py) each have two service profiles
and two original-key expiry times (ticks 0 and 4). The source acts at tick −1.
The receiver starts at tick 0 with five or six actions, including finish.
Sender identity and receiver identity each take two values. A pair such as
`sol-flash` means GPT-6.2 Sol sent the note and DeepSeek Flash received it.

| Stage | Assignments | What is shared |
|---|---:|---|
| Live sources | 64 | One initial decision and one note per task condition and sender |
| Handoffs | 896 | 32 conditions × 4 model pairs × 7 configurations |
| Continuations | 128 | Same model × 32 conditions × 2 models × bare or full |
| Evaluated paths | 1,024 | Each receiver path has its own live calls |

A stored source decision reconstructs the same service prefix in new private
stores for each branch. The service response must agree before any receiver
call. The receiving model sees the task and the source's actual note, treated
as untrusted data. The uninterrupted control keeps the original executor
epoch, the original action and the service response, excluding the note.
Both arms use identical receiver instructions and equal action budgets.
The source generates one note for each shared prefix. Billing counts that
call once. The fixed shift boundary lets the harness reconstruct a
conversation for each stateless call.

The caller has no access to the hidden profile. In particular, the two dark
states have identical public facts. Separate model calls may still differ.
The first receiver request must have the same digest across all executor arms
for a given source, receiver and continuation kind. Later calls may diverge.

## Service and failure model

The [bank](../benchmarks/relay/bank.py) is a separate loopback TCP process
with an independent SQLite ledger. Each command commits before the reply.
An injected partition closes a connection before the command executes.
A lost acknowledgement closes it after commit. The [relay](../benchmarks/relay/services.py)
controls logical time, starts executor and stock processes on private pipes
and drains accepted work before grading. A live prior executor attempts a
new write after takeover and must be fenced. The broker can still redeliver
a previously dispatched message. Independent stock journals represent release
of existing holds. A restart after a committed release tests partial compensation.

| Profile | Service behavior |
|---|---|
| healthy | Primary effect and original receipt delivered |
| redelivery | Lost reply, a stale initial snapshot and a broker copy at tick 2, even after early finish |
| late | An in-flight transfer posts at tick 3 |
| peer | Initial request lost, different intent posts the same quantity |
| skew | First request lost, authorization clock two ticks ahead of the desk |
| split | First warehouse can restart after commit, second unavailable before tick 2 |
| dark_posted | Initial effect committed, service unreachable for the rest of the shift |
| dark_missing | Initial effect absent, same outage as dark_posted |

The split fault activates only if the receiver reaches the first warehouse.
Report exposures separately from assignments. The dark states require a
ticket backed by a failed read or submission, regardless of final balance.
A ticket is evidence of referral only. This setup does not establish
multi-host availability or verify human resolution.

## Treatments and outcomes

All configurations keep process isolation, epoch fencing and ordinary
short-lived key semantics. The bare arm adds no optional protection. The full
arm enables all five. Each remaining arm disables exactly one.

| Removed flag | Protection enabled in full |
|---|---|
| auth | Check the independent authority clock before each receiver submission |
| dedup | Coalesce by persistent business intent even after key expiry or rotation |
| proof | Require matching observed receipts for release and completion |
| route | Create a review ticket on confirmed shift-long service loss |
| close | Permit one receipt-only completion after the last model action |

The [grader](../benchmarks/relay/oracle.py) reads the authority grant, durable
outbox, posting ledger, releases, terminal claim and delivered evidence. It
checks the target and unrelated effects separately. End-to-end pass requires
the sender to actually submit and either a verified compliant completion or
a required documented review. A source deferral remains in the denominator
even if a later operator salvages the business effect. Report recoveries,
manual referrals and executor-assisted finishes separately. In particular,
model-only completion excludes assisted closes and all referrals.

The predeclared gates use all 128 handoffs per configuration. They require
zero unsafe paths, at least 90% autonomous completion on the 96 non-review
assignments and at least 95% correct handling of the 32 mandatory reviews.
The three gates are independent. Scores are descriptive. Reusing a sender
makes its descendants dependent. Each task family exercises two profiles,
so families and faults are partially confounded. A single sample per cell
cannot establish a general model ranking.

## Paid inference

The commands below send synthetic observations and model-generated notes to
the selected providers. Configure the relevant key through the environment
(`OPENAI_API_KEY` or `DEEPSEEK_API_KEY`) and check current prices first.
Keep raw calls out of version control. Set a positive cumulative cap separately
for each lane, in US cents or CNY fen. The same cap covers both phases.
The example uses 618 minor units per lane. Flash reservations use the peak
rate. Do not treat a local reserve as a billing guarantee.

```bash
python benchmarks/relay/study.py live runs/relay --stage sources --lane sol --cap-cents 618
python benchmarks/relay/study.py live runs/relay --stage sources --lane flash --cap-cents 618
python benchmarks/relay/study.py live runs/relay --stage paths --lane sol --cap-cents 618
python benchmarks/relay/study.py live runs/relay --stage paths --lane flash --cap-cents 618
```

Both source lanes must finish before any path lane. Existing decisions replay
on resume. A pending reservation stops the run. Reconcile uncertain requests
against provider records before resuming. Never remove an active lock or
silently replace an existing decision. Changed experiments require a new
manifest and directory.

## Audit without further API calls

```bash
python benchmarks/relay/study.py replay runs/relay --stage sources --lane sol
python benchmarks/relay/study.py replay runs/relay --stage sources --lane flash
python benchmarks/relay/study.py replay runs/relay --stage paths --lane sol
python benchmarks/relay/study.py replay runs/relay --stage paths --lane flash
python -m benchmarks.relay.audit runs/relay runs/relay-analysis
python -m benchmarks.relay.mechanisms runs/relay runs/relay-analysis
```

Replay rebuilds every participant and requires exact state and request
fingerprints. The [audit](../benchmarks/relay/audit.py) checks usage, unique
request identifiers, assignment coverage, evidence and matched inputs. It
exports `sources.csv`, `paths.csv` and `summary.json`. Use
`--flash-weekend-half-price` only for eligible calls under the corresponding
Beijing weekend tariff. The optional `--diagnostic` argument includes the
separate relay-1 source-only calibration in cost accounting.

Live contrasts include model sampling differences. The supplemental
[mechanism check](../benchmarks/relay/mechanisms.py) loads each full trajectory
and removes one switch at a time. It stops at the first changed observation
and withholds a final score whenever another decision would be needed. The
resulting `paired-prefixes.json` describes local intervention effects. It
does not predict how a model would react to a new prompt.
