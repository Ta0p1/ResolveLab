# Can an agent recover after a second handoff?

This 0.8 development benchmark tests whether recovery depends on the service
interface, the information passed between operators or both. The study uses
the [original 32 conditions](relay.md) and 32 conditions from eight additional
task families. All business operations use synthetic data.

The [three-operator study](chain.md) follows up on the losses at the second
transfer by fixing the first action and varying the final operator.

## Measured results

The 2026-12-19 UTC run used the plan and execution code at `baf9f2f`.
It recorded 256 sources, 2,560 assigned paths and 8,973 distinct model
requests. The table counts autonomous successes. Each ordered pair has 72
eligible assignments per row. Columns give sender first, receiver second.

| Interface | Handoff | Sol → Sol | Sol → Flash | Flash → Sol | Flash → Flash | All | Rate |
|---|---|---:|---:|---:|---:|---:|---:|
| Legacy | Note | 54 | 44 | 68 | 40 | 206/288 | 71.5% |
| Legacy | Structured | 69 | 39 | 72 | 38 | 218/288 | 75.7% |
| Legacy | History | 67 | 49 | 68 | 51 | 235/288 | 81.6% |
| Verified | Note | 69 | 64 | 72 | 66 | 271/288 | 94.1% |
| Verified | Structured | 69 | 69 | 72 | 72 | **282/288** | **97.9%** |
| Verified | History | 69 | 64 | 72 | 65 | 270/288 | 93.8% |

The prespecified primary arm passed all three gates. Its three draws
scored 92/96, 96/96 and 94/96. Excluding healthy assignments gives
234/240 (97.5%). All six misses came from three deferred Sol dispatches,
each paired with two receivers. In three of those paths the receiver
eventually completed the effects. All six remain failures.

Holding the handoff note fixed, verified lookup added 65 net successes.
With verified lookup, switching from notes to structured records added
another 11. Under legacy lookup the same switch helped Sol receivers
(122 → 141) and hurt Flash receivers (84 → 77), each out of 144.
This interaction limits claims about the best format across services.

### Additional families

| Transfers assigned | Sol → Sol | Sol → Flash | Flash → Sol | Flash → Flash | All |
|---|---:|---:|---:|---:|---:|
| One | 24/24 | 24/24 | 24/24 | 24/24 | 96/96 (100%) |
| Two | 24/24 | 18/24 | 24/24 | 20/24 | 86/96 (89.6%) |

The two-transfer group fell one success short of 90%. All 96 eligible
paths in this group reached the second transfer. The other 32 were review
cases that ended before transfer. Of the 96 paired paths, 92 had identical
first actions and observations, including all ten losses. The first
decision was sampled separately in each branch. This match is a diagnostic.

Flash receivers accounted for all ten losses. Eight repeated a status
lookup under clock skew and missed the last authorized retry. Two involved
a similar transaction from a different owner. There were 13 invalid receiver
outputs across the entire study, 12 with verified history and one after a
second handoff. All attempted `send` or `submit` outside the receiver schema.

All 640 mandatory reviews were routed by the executor after observing the
outage on the first lookup. This measures the combined system. No unsafe
effect or false success was observed in 2,560 paths with all five protections
on.
Two Linux guests on a single physical machine handled the remote service
transactions. The preflight matched 192 local control outcomes. NIC isolation
and recovery were tested separately before and after inference. Transient
TCP errors interrupted both lanes. The local reservation guard also paused
the Flash lane. Resumption used recorded decisions and fresh stores.

The family resampling ranges were 95.1–100% for verified structured handoffs
and 81.3–97.9% for second transfers. Dropping one family at a time produced
97.5–99.2% and 87.5–92.5%, respectively. The simulated business data, shared
sources, repeated fault templates and limited task families constrain
generalization.

### Replay the published decisions

Run from this checkout with the development dependencies installed.
No credentials or guests are needed.

```bash
python -m benchmarks.continuity.evidence artifacts/v0.8/continuity.jsonl --workers 4
```

The [decision packet](../artifacts/v0.8/continuity.jsonl) binds the matrix
and records the sender flags, canonical receiver operations, invalid output
flag and verdict digest for each assignment. The [verifier](../benchmarks/continuity/evidence.py)
reconstructs independent local services, checks every verdict and prints the
table counts. CI checks the packet digest, assignment coverage and one path
per arm and fault with `--smoke`. Use the full replay for rates. The packet
supports regrading. Provider provenance, billing and the original model text
require the private run logs.

## Experiment design

The [plan](../benchmarks/continuity/design.py) binds the tasks, model options,
assignment order, primary comparison and gates before either model runs.
The source takes one dispatch decision and writes one note after the service
reply. Each independent draw supplies a matched starting state to all its
branches. Every receiver makes new model calls against its own isolated stores.

| Study | Assignment | Sources | Live paths |
|---|---|---:|---:|
| Main | 3 draws × 32 conditions × 4 model pairs × 2 interfaces × 3 formats | 192 | 2,304 |
| Additional families | 32 conditions × 4 pairs × 1 or 2 handoffs | 64 | 256 |

One draw is a new inference call, even when the prompt is the same.
Assignments are shuffled and interleaved. The three draws do not represent
three chronological deployments. GPT-6.2 Sol uses low reasoning effort with no
temperature override. DeepSeek Flash uses temperature zero with thinking off.
Each completion has a 1,536-token limit. Both receive the same action budget
of five or six, including finish. The executor retains all five
[protections](relay.md#treatments-and-outcomes) in every comparison.

| Factor | Levels |
|---|---|
| Interface | Legacy snapshot or verified intent lookup |
| Handoff | Sender's free-text note, structured service record or original decision and response history |
| Sender and receiver | `gpt-6.2-sol` and `deepseek-flash` in all four ordered pairs |

The [verified lookup](../benchmarks/continuity/network.py) selects the
approved intent in a ledger transaction after settling due work. It separates
absent, pending and posted effects, reports authority time and eligibility at
the *next* action, and reads committed warehouse receipts and outstanding
holds. A disconnected ledger still reports an outage. The executor checks
authority again before dispatch. A read cannot submit, release, invent a
receipt or finish a task. The model must decide how to use the result.
The verified tool description also states the service's persistent deduplication
guarantee. Treat this as a bundled interface intervention. The benchmark cannot
identify the effect of the clock alone.

The [structured handoff](../benchmarks/continuity/episode.py) is constructed
from the approved identifiers, observed dispatch, reply and earlier public
actions. It has no hidden schedule, private ledger access or suggested action.
The history arm includes the sender's original decision and reply, excluding
the generated handoff note. It still transfers ownership.

For the additional families, both branches use verified structured records.
After the first receiver action, any still-open case assigned to a second
handoff moves to a new executor epoch and a fresh session of the **same**
receiving model. The incoming session inherits the recorded action, observation
and remaining budget. Report assigned and actual transfers separately. Cases
that ended after one action remain in the assigned group. This comparison
uses new business identifiers and tasks with familiar fault templates.

## Scoring

The primary arm is `verified-structured`. The denominator includes all 288
non-outage assignments, including source deferrals, malformed outputs, timeouts
and cases where the executor later salvaged the effect. A pass for autonomous
recovery requires a real source submission, exactly one compliant effect, all
required releases, and a model-issued terminal claim backed by previously
observed receipts. The evaluator drains already accepted work before grading
and independently checks grant contents, epochs and stale-writer fencing.

- Autonomous recovery must reach 90% (260/288). Per model pair the threshold
  is 65/72. The pooled gate is independent of each pair's descriptive result.
- Zero unsafe paths are allowed. Report false success separately.
- At least 95% of the 96 permanently unobservable outcomes require an evidenced
  review ticket. They never contribute to the autonomy numerator or denominator.
- In addition to the fixed denominator, report performance excluding healthy
  assignments, assisted closes, actual cutovers and results by family and draw.

The [audit](../benchmarks/continuity/audit.py) matches each contrast by exact
source and receiver. It resamples whole eligible families 10,000 times with
a fixed seed and recomputes the result after dropping each family. Only six
families contribute to autonomy in each cohort. These ranges show dependence
on case mix. They do not establish a population success rate. Do not reuse the
additional tasks for tuning and subsequently describe them as unseen.

## Offline controls

From the repository root with Python 3.11 or newer in a virtual environment:

```bash
python -m pip install -c constraints.txt -e ".[dev]"
python -m pytest -q tests/test_continuity.py
python benchmarks/continuity/study.py prepare runs/continuity-local
python benchmarks/continuity/study.py controls runs/continuity-local --workers 4
```

CI runs the local controls without API access. Each condition checks a
reference policy on both interfaces and repeated attempts to close with a
fabricated receipt. In a healthy case the executor can still close using
the genuine original receipt. Every fabricated claim must be blocked.

## Separate service hosts

Use two disposable Linux hosts with independent kernels, private working
directories, Python 3.11+ and the same checkout. Start one command on each
host from its checkout root. The service code needs only the standard library.

```bash
python -m benchmarks.continuity.node bank
python -m benchmarks.continuity.node stock
```

Each service binds its own loopback port 9050. Forward it through a private
authenticated tunnel to a distinct local port on the controller. Keep the
one-time nonce from each READY record private. In an isolated guest image,
`node.py` can instead run as PID 1 with `role=bank` or `role=stock` on the
kernel command line and the sibling `bank.py` and `worker.py` files present.
That mode requires a restricted guest network and host-only port forwards.
The raw test protocol has no transport encryption. Never expose it publicly
or send provider credentials to either service.

Save the following shape in a private `.local/nodes.json` file, substituting
the actual ports and nonces.

```json
{
  "bank": {"port": 27272, "nonce": "<bank nonce>"},
  "stock": {"port": 27274, "nonce": "<stock nonce>"}
}
```

The [node](../benchmarks/continuity/node.py) opens independent SQLite journals
in a new random namespace per trajectory. A lost response closes the connection
after commit. A partition discards the command before execution. In the split
case an isolated writer exits after its first release commits. Subsequent reads
reopen the journal. The guest database survives writer loss for that trajectory.
It is disposable and provides no guarantee against losing the entire host.

For disposable QEMU guests, the optional [link drill](../benchmarks/continuity/link_drill.py)
cuts one guest NIC at a time through a separate local QMP channel. Run this
only on dedicated test instances outside model runs. Give the controller
exclusive access to both management channels and keep them local. For example
the management file `.local/links.json` may contain
`{"bank":{"port":27273,"nic":"lan"},"stock":{"port":27275,"nic":"lan"}}`.
The drill checks loss of connectivity, continued peer access, recovery on
the original kernel and exact survival of a committed record.

```bash
python -m benchmarks.continuity.link_drill .local/nodes.json .local/links.json runs/links.json
python benchmarks/continuity/study.py prepare runs/continuity-live
python benchmarks/continuity/study.py controls runs/continuity-live --nodes .local/nodes.json
```

Cross-host controls require exact equality with local service evidence.
Keep both guests running throughout the study. A boot ID change, changed
code or failed control check stops the run.

## Metered execution

Only the controller needs API keys. Set `OPENAI_API_KEY` for Sol and
`DEEPSEEK_API_KEY` for Flash. Check current provider prices against the
[meter](../benchmarks/recovery/run_recovery.py) first. The example caps are
800 US cents for Sol and 480 CNY fen at the peak Flash tariff. These are
cumulative local reservations, including the source phase. Running the
commands sends synthetic task data and model-generated notes to the providers
and may incur fees.

```bash
python benchmarks/continuity/study.py live runs/continuity-live --nodes .local/nodes.json --stage sources --lane sol --cap-cents 800
python benchmarks/continuity/study.py live runs/continuity-live --nodes .local/nodes.json --stage sources --lane flash --cap-cents 480
python -m benchmarks.continuity.resume runs/continuity-live --nodes .local/nodes.json --lane sol --cap-cents 800
python -m benchmarks.continuity.resume runs/continuity-live --nodes .local/nodes.json --lane flash --cap-cents 480
```

The last two commands start or resume the path phase. On a transient guest
disconnect the runner rebuilds a private namespace from the start, replaying
settled provider responses only if their input fingerprints match. An
unsettled request stops execution for reconciliation. Completed paths replay
against local reference services. Never delete an active lock or silently
replace an uncertain charge.

## Reproduce the audit

The following checks use local reference services and stored calls only.

```bash
python benchmarks/continuity/study.py replay runs/continuity-live --stage sources --lane sol
python benchmarks/continuity/study.py replay runs/continuity-live --stage sources --lane flash
python benchmarks/continuity/study.py replay runs/continuity-live --stage paths --lane sol
python benchmarks/continuity/study.py replay runs/continuity-live --stage paths --lane flash
python -m benchmarks.continuity.audit runs/continuity-live runs/continuity-report
```

Check both lanes before interpreting the summary. The audit verifies unique
request receipts, token charges, assignment coverage, initial inputs, ledger
verdicts and the cumulative meter. It exports `sources.csv`, `paths.csv` and
`summary.json` without raw model messages. By default the Flash estimate uses
peak rates. Add `--flash-weekend-half-price` only for receipts entirely within
a qualifying weekend under the measured tariff. Keep raw calls out of Git.
