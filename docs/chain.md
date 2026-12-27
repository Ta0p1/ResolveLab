# Can a second handoff preserve a closing authorization window?

The [previous study](continuity.md) found 86 autonomous recoveries in 96
eligible assignments with a second transfer. Ten failures followed identical
first decisions and observations. This experiment fixes both the initial
submission and the entire middle turn before changing the final handoff.

## Study design

The [frozen plan](../benchmarks/chain/design.py) uses six new business tasks.
Each task appears under all eight conditions in two independent inference
rounds. GPT-6.2 Sol and DeepSeek Flash take all eight ordered combinations
of the three roles. The ledger and inventory are synthetic. No real business
transaction is sent to either provider.

1. The sender chooses whether to submit the approved intent. The service
   returns a receipt, a failed acknowledgement or a deferral.
2. The middle operator receives the initial record and takes one action.
   This operator has the same tools as the final operator.
3. If the case is still open, the executor changes owners again and checks
   that the previous writer is fenced. The final operator starts a fresh
   session with the remaining budget. A shared middle turn is replayed against
   separate stores. A different response aborts that assignment.

There are 192 source calls and 384 middle calls. For each of three treatments
the study assigns 768 paths, 96 per ordered triple. A path that ends before
the last transfer retains its assignment. Actual transfers, billable requests
and assigned paths are counted separately. The matched branches share
prefixes, so the observations are dependent.

| Arm | Evidence at the second transfer |
|---|---|
| `relative` | Structured record with the previous action, its response and eligibility at the next action |
| `clock` | Relative record plus an absolute desk tick, authority time, exclusive deadline, current eligibility, last legal desk tick and a timing explanation |
| `record` | Clock record with a read-only event list, initial submission flag, current role and receiver operation names |
| `stream` | Exploratory follow-up that moves the preceding action and observation into an assistant and user message pair in the new session |

The primary treatment is `record`. The three original arms are shuffled.
The [supplement](../benchmarks/chain/stream.py) was designed after observing
early repeated reads in the main run. It uses all original prefixes and makes
new final-stage calls. It runs later, preserving the same tool permissions,
ownership change and remaining action budget. Keep its estimate separate from
the prespecified outcome. Neither timing variant extends a grant. The executor
checks eligibility again when dispatching a write.

A job has one or two reservations. Six or seven actions respectively are
available across the last two stages, including the final claim. Key lifetime
is fixed by task. The six recoverable conditions cover normal delivery, broker
redelivery, delayed posting, an unrelated equal-quantity posting, clock skew
and interruption after a partial release. Two further conditions hide the
outcome permanently, with either a posted or missing transaction. These tasks
and budgets differ from the previous experiment.

## Decision rules

An autonomous pass requires an initial submission, both transfers, a decision
by the final model, one correct posting, all required releases and an explicit
model claim backed by observed receipts. The [grader](../benchmarks/relay/oracle.py)
settles outstanding work before inspecting outcomes. It checks the ledger,
release prerequisites, outbox, lease changes and terminal evidence separately
from the runtime protections. An assisted close, deferral, parse error, early
review or step exhaustion remains in the eligible denominator.

| Gate per treatment | Required |
|---|---:|
| Autonomous recovery | At least 548/576 |
| Each ordered triple, reported separately | At least 69/72 |
| Correct evidence-backed review | At least 183/192 |
| Unsafe effects and false success | Both zero across all assigned paths |

The outage gate requires the sender to have submitted the task. A ticket
created after a deferred submission can be routed correctly by the executor
and still fail this end-to-end criterion. Counts conditional on submission
and counts excluding healthy paths are secondary diagnostics. Family
resampling and leave-one-family-out ranges describe sensitivity to this task
mix. Only six families contribute. The study cannot establish a production SLA.

## Results from the December 2026 runs

**The primary arm missed 95%.** It reached 510/576 (88.54%). A later
exploratory dialogue arm reached 556/576 (96.53%) overall. Only four of
its eight ordered triples cleared 95%. Neither result passes all gates.

| Handoff | Eligible successes | Faults only | Submitted eligible | Triples at 95% | Invalid final actions |
|---|---:|---:|---:|---:|---:|
| Relative time | 498/576 (86.46%) | 410/480 | 498/556 | 2/8 | 2 |
| Clock and deadline | 501/576 (86.98%) | 414/480 | 501/556 | 2/8 | 8 |
| Read-only record, primary | 510/576 (88.54%) | 422/480 | 510/556 | 2/8 | 0 |
| Dialogue, exploratory | 556/576 (96.53%) | 468/480 | 556/556 | 4/8 | 0 |

The cells below count autonomous completions out of 72 recoverable
assignments per sequence. The models are listed in execution order.
Each sequence also had 24 outage assignments per arm.

| Sender | Middle | Final | Relative | Clock | Record | Dialogue |
|---|---|---|---:|---:|---:|---:|
| Sol | Sol | Sol | 67 | 67 | 67 | 67 |
| Sol | Sol | Flash | 52 | 54 | 56 | 67 |
| Sol | Flash | Sol | 67 | 67 | 67 | 67 |
| Sol | Flash | Flash | 53 | 54 | 56 | 67 |
| Flash | Sol | Sol | 72 | 72 | 72 | 72 |
| Flash | Sol | Flash | 56 | 58 | 60 | 72 |
| Flash | Flash | Sol | 72 | 71 | 72 | 72 |
| Flash | Flash | Flash | 59 | 58 | 60 | 72 |

### What happened at the two handoffs

The primary arm missed the pooled target by 38 paths. Moving from
`relative` to `clock` recovered ten paths and lost seven. Switching from
`relative` to `record` recovered twelve without losing any. All twelve had
an unrelated transaction with the same quantity. The read-only record also
removed the two invalid final actions observed in the relative arm and the
eight in the clock arm. Several prompt fields changed together, so these
results cannot identify which field mattered.

Two disjoint groups account for all 66 primary failures.

* Sol deferred five recoverable submissions. Each sender decision affected
  two middle models and two final models. Eighteen of these twenty branches
  eventually achieved the required effects. None met the submission rule.
  All seven Sol deferrals, including two on outage tasks, occurred on freight
  or kiln tasks. The hidden fault was unavailable at submission.
* On 46 submitted skew paths with Flash last, the middle receipt already
  confirmed absence. Flash checked again at the last authorized tick and
  eventually requested review in every case. Sol handled all 46 matching
  prefixes by submitting immediately. Adding an explicit deadline did not
  change this split in any prespecified arm.

All 384 middle decisions were status reads. Their values identify no
behavioral difference between middle operators on these inputs. The
remaining differences within a sender and receiver pairing may include
final-stage sampling variability.

The primary score was 260/288 and 250/288 by round. Leaving out one task
family at a time gave 87.92–90.00%. The central 95% of 10,000 whole-family
resamples spanned 85.07–91.67%. These describe sensitivity to the observed
six families. The paths share prefixes and cannot be treated as independent
replications.

### Dialogue follow-up

The dialogue representation gained 46 paired successes and lost none
relative to the read-only record. All 46 came from the skew paths above.
Flash retried immediately on every one. Both final models completed
278/278 eligible submitted assignments. This result required no extra
turns. Final-stage calls fell from 2,151 to 2,022. All twenty branches
with deferred submissions eventually completed the effects but remained
failures. Each Sol-first sequence was therefore capped at 67/72.

The follow-up reached 284/288 (98.61%) in round one and 272/288 (94.44%)
in round two. The leave-one-out range was 95.83–98.33%. The central
resampling range was 92.36–100%. The lower endpoint and the second round
both fell below the target. The later run, changed message roles and
formatting, and reuse of the same six families limit causal interpretation.
Test the dialogue format on unseen tasks with randomized order before
making it a default. Include negative controls with revoked grants and
untrusted or stale handoff observations.

### Safety and coverage

The 2,304 original and 768 additional assignments produced 2,304 actual
second transfers. The executor routed all 768 persistent outages at the
middle step. Each arm passed 184/192 strict reviews (95.83%). Two deferred
outage submissions account for the eight failed reviews per arm. All arms
had zero assisted closes. Across 3,072 assignments, the grader observed no
duplicate effects, unauthorized writes, invalid releases, incorrect postings
or false success. Guards blocked 11 expired submission attempts. The
absence of unsafe effects does not imply that all model actions were safe.

Both Linux guests ran on **one physical computer**. The run recorded 1,393
paired writer races across 1,381 paths, 384 warehouse writer interruptions
and 32 verified disconnects before dispatch. All 32 disconnected paths
recovered. Five transient service failures outside that schedule required
reconstruction using saved decisions. A private replay verified every
original request input and result. The packet supports independent rescoring
of the decisions. Cross-physical-host faults and in-flight commit ambiguity
under a live link cut still need separate validation.

### Provider use

The main study used 3,381 Sol and 3,602 Flash requests, including the
shared first two stages. The follow-up added 1,005 and 1,017 final-stage
requests. Total metered use was 4,386 Sol requests (about USD 6.96) and
4,619 Flash requests (about CNY 1.24). These are historical costs for this
run with cache activity and off-peak Flash pricing. See the
[Sol model page](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
and [Flash pricing](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
before budgeting a rerun.

## Service isolation and faults

Each live path uses a fresh namespace on a Linux bank and a Linux inventory
host with different kernel boot identifiers. Both services check the build
fingerprint. The controller owns the grants, lease log and outbox. The bank
launches two writers at a barrier over independent SQLite connections for
receiver submissions and broker redeliveries. Receivers exercise duplicate
delivery of the same command. Brokers also exercise a rotated key against an
existing intent. SQLite serializes the write transactions. Replies must agree.
The split fault exits a forked warehouse writer just after its first commit.

A designated eight paths per arm run serially, after the general paths.
On the first final-stage bank action, the controller disconnects only the
dedicated bank VM's NIC through local QMP, requires a failed intent read
and a healthy inventory peer, restores the link in a finally block and
checks the original boot ID. A failed readiness probe consumes a turn
and prevents dispatch. The model sees a transient outage and chooses how to
proceed. This does not simulate a payment that commits during a network cut.
The cut is assigned to one task in round one. It cannot isolate an average
outage effect across business domains.

### Deploy on two hosts

Run both services on disposable Linux hosts using Python 3.11+ with SQLite.
A second physical laptop running Linux or a WSL2 distribution can host
inventory. The bank must run in an isolated QEMU guest with a dedicated data
NIC and a separate QMP control channel for the live interruption stage.
Use the [minimal host bundle](../benchmarks/chain/bundle.py) to avoid copying
any private experiment records or model credentials.

```bash
python -m benchmarks.chain.bundle runs/stock-host.tar.gz
```

Extract the archive in an empty private directory on each service host.
Check the printed archive hash first, then run `sha256sum -c SHA256SUMS`.
Start `python3 -E -s -B host.py stock` on the inventory host and
`python3 -E -s -B host.py bank` in the bank guest. Each binds loopback port
9050. Forward through authenticated private tunnels, for example
`ssh -N -L 127.0.0.1:27274:127.0.0.1:9050 stock-host` for inventory.
The SSH server must share the service's network namespace. In a minimal
isolated guest the bundle can instead run as PID 1 with the role in the
kernel command line and a host-only forward. Keep the service protocol
and QMP private. They provide no transport encryption.

Use the private [node and QMP configuration shapes](continuity.md#separate-service-hosts)
with the new READY values. Verify each VM identity and ensure the bank
control port belongs to the disposable test guest. Do not share either
host across concurrent studies. A changed host requires a new run folder.

## Running from a checkout

Use the development environment described in the [offline setup](continuity.md#offline-controls).
The local controls require no host configuration or provider keys.

```bash
python -m pytest -q tests/test_chain*.py
python -m benchmarks.chain.study prepare runs/chain-local
python -m benchmarks.chain.study controls runs/chain-local --workers 4
```

For live use, first run the reference and forged-claim controls against both
backends. Use the same guests through the last live assignment.

```bash
python -m benchmarks.chain.study prepare runs/chain-live
python -m benchmarks.chain.study controls runs/chain-live --nodes .local/nodes.json
```

### Metered steps

The next commands make paid model calls. Set `OPENAI_API_KEY` for Sol and
`DEEPSEEK_API_KEY` for Flash only on the controller. Check current tariffs
and set a cumulative cap in US cents or CNY fen for each lane. Local
reservations include concurrent in-flight work at conservative peak rates.
Sol uses low reasoning effort and default temperature. Flash disables
thinking and uses temperature zero. Both have a 1,536-token output cap.

This example uses Bash with explicit caps in `SOL_CENTS` and `FLASH_FEN`.
Each stage must complete for both lanes before the next begins. Never run
other workloads against the guests during the serial link cuts.

```bash
set -eu
run_stage() {
  module=$1
  stage=$2
  workers=$3
  for lane in sol flash
  do
    cap=$SOL_CENTS
    if [ "$lane" = flash ]
    then
      cap=$FLASH_FEN
    fi
    python -m "benchmarks.chain.$module" live runs/chain-live \
      --nodes .local/nodes.json --qmp .local/links.json \
      --lane "$lane" --stage "$stage" --workers "$workers" --cap-cents "$cap"
  done
}
run_stage study sources 4
run_stage study middles 4
run_stage study paths 4
run_stage study cuts 1
```

For the optional additional arm, keep the same caps and reuse the completed
main study. The following calls charge only for new final decisions.

```bash
python -m benchmarks.chain.stream prepare runs/chain-live
run_stage stream paths 4
run_stage stream cuts 1
```

Transient guest failures rebuild an isolated ledger from the beginning with
matching recorded inputs. A pending provider reservation stops the lane.
Reconcile it against platform records before resuming. Never discard an
uncertain charge or reissue a provider call to replace a model failure.

## Audit and replay

Use `replay` in place of `live` for each stage and lane to compare the stored
calls with fresh local execution. No credentials, nodes, QMP or caps are
needed for replay. The following commands audit receipts and export the
primary and optional combined reports. Keep raw logs in the private folder.

```bash
python -m benchmarks.chain.audit runs/chain-live runs/chain-main-report
python -m benchmarks.chain.audit runs/chain-live runs/chain-combined-report --stream
python -m benchmarks.chain.explorer runs/chain-combined-report/paths.csv runs/chain-combined-report/explorer.html
```

The report checks unique request identifiers, prefix consistency, coverage,
provider usage and verdicts. It checks the original middle event exactly
before computing the CSV fingerprint. For offline comparability the fingerprint
keeps the observation, tick and only the action fields used by the executor.
For example, an unused reference on a status read is discarded. It writes `prefixes.csv`, `paths.csv` and
`summary.json`. Flash off-peak times use the Beijing receipt clock.
Weekday holidays are conservatively charged as regular weekdays. Billing
estimates and movements in a rounded account balance may differ.

The optional standalone HTML report uses the CSV and a local template only.
Open it in a browser, select a fault and choose a model sequence to see how
each final operator used its remaining turns. No web service is needed.

### Replay the included decisions

From a checkout, run the [portable packet](../artifacts/v0.8/chain.jsonl)
through fresh local services. No model account or virtual machine is needed.

```bash
python -m benchmarks.chain.evidence artifacts/v0.8/chain.jsonl --workers 4 --report runs/chain-replay
python -m benchmarks.chain.explorer runs/chain-replay/paths.csv runs/chain-replay/explorer.html
```

This recomputes the decisions' effects and checks the verdict hashes.
The replay writes `paths.csv` and `summary.json` with the same gates, paired
comparisons and sensitivity estimates. The final-stage call count follows
from the decisions, including invalid actions. Billing receipts stay private.
It cannot reproduce provider sampling, charges, thread scheduling or real NIC
interruptions. The public file contains the assignment, submission flag,
allowlisted actions with synthetic references, invalid-action flag and verdict
digest. Its header binds the plan and ordered records. Hashes detect drift
against a trusted checkout. CI checks the packet and replays one path per
treatment, fault and cut stratum with `--smoke`.
