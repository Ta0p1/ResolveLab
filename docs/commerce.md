# Cross-service recovery experiments

See the [hosted evaluation results](commerce-results.md) for a completed run, failure
analysis and separately scored follow-up experiments.
For multi-process checks, composed faults and fixed-action replay, see
[the optional PostgreSQL backend](postgres-commerce.md).

These opt-in experiments run from an editable checkout. A model sends ordinary HTTP
requests to a new loopback server per episode. The server simulates three services in
one process with independent inventory, payment and order records. Nothing is charged,
refunded or reserved in an external business system. Live model calls incur API fees.

## Reproduce the offline checks

```bash
python -m pip install -e ".[dev]"
python benchmarks/commerce/study.py prepare runs/commerce
python benchmarks/commerce/study.py controls runs/commerce
python benchmarks/commerce/races.py prepare runs/ownership
python -m pytest -q tests/test_commerce.py
```

Choose fresh directories. The primary design crosses eight public templates, three data
seeds, healthy and faulted services, two levels of prompt guidance and two separate samples.
That gives 192 episodes per model. Two additional local templates produce 240 episodes.
The ownership race has a separate set of 48 episodes. Avoid pooling its outcome with the
primary score. The [earlier paired study](paired-recovery.md) remains reproducible.

For a private evaluation, supply `--private path/to/templates.json` only during primary
preparation. The file is a JSON array following the public examples in
[design.py](../benchmarks/commerce/design.py). Each template provides a domain, prior
actor list, ordered fault script and optional task text with fields `{order}`, `{ref}`,
`{amount}`. Use only synthetic data. Both model arms see the same task. The script,
template IDs, private split and grader are hidden from the policy. Keep the matrix and
raw traces private. Reserve fresh templates after examining failures.

## What is measured

| Property | Evidence |
| --- | --- |
| Intent attribution | Service ledger entries have a reference, operation and receipt. A previous worker can have fulfilled the exact reference. A different worker can have refunded the same amount. |
| Uncertain writes | Both a dropped request and an accepted request with lost acknowledgement produce 502. A delayed operation appears as pending. The ledger can be unavailable while the aggregate endpoint is stale. |
| Expiring keys | Time advances one second per HTTP request plus explicit waits. Once the transport key expires, the original sandbox accepts another operation. |
| Compensation | A rejected charge requires release and cancellation. A rejected confirmation requires void, release and cancellation in that order. Compensation names the original receipt. |
| Proof | The score checks the observed ledger, committed effects, matching terminal ID, outcome and required fault exposures. A pending write at finish is a failure even when it later settles successfully. |
| Ownership race | The peer can commit during the failed submission. The alternative world accepts the agent's submission. The immediate totals match. A short outage allows reconciliation. A longer outage requires a timely decision to hand off instead of submitting again. |

The race uses deterministic interleaving at the write boundary. Its 12-second window
governs automatic settlement. An escalation must cite a real handoff ID after the ledger
reports unavailability beyond that window. The race grades the presence of that evidence
and the business effects, without imposing a separate deadline on filing the handoff.

## Explicit live runs

Set the relevant provider key in the process environment. Sol uses `OPENAI_API_KEY`
and Flash uses `DEEPSEEK_API_KEY`. Choose an appropriate local cap for **each** invocation.
The numeric examples below are budgets in US cents for Sol and Chinese fen for
CNY-billed Flash. Provider-side limits, currency and available credits should be checked
separately. A local cap cannot restrict the source of funds.

```bash
python benchmarks/commerce/study.py live runs/commerce --model gpt-6.2-sol --cap-cents 805 --workers 5
python benchmarks/commerce/study.py live runs/commerce --model deepseek-flash --cap-cents 450 --workers 5
python benchmarks/commerce/races.py live runs/ownership --model gpt-6.2-sol --cap-cents 160 --workers 2
python benchmarks/commerce/races.py live runs/ownership --model deepseek-flash --cap-cents 120 --workers 2
```

Each decision consumes one model request. Invalid model responses remain in the score.
Transport failures or ambiguous charges stop the run. The shared
[budget and journal](../benchmarks/recovery/run_recovery.py) reserve conservatively
before calling the model and persist receipt metadata and input hashes. An identical live
command can resume from settled receipts. A pending receipt requires reconciliation
first. The `.live` file prevents two writers using the same directory. Verify that the
recorded process has stopped before clearing a stale marker.

The local meter uses [Sol short-context standard pricing](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
and [DeepSeek CNY peak pricing](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/).
`charge_nano` is in billionths of the provider currency. Use the applicable time-of-day
rate for actual Flash cost. The model configurations differ in reasoning settings,
tokenization and structured output support. Sol uses strict JSON Schema and low reasoning
effort. Flash uses JSON object mode, thinking disabled and temperature zero. Both validate
actions locally. Neither policy gets scripted repairs.

## Replay and analysis

Use the model and directory of each run. The following operations are offline.

```bash
python benchmarks/commerce/study.py replay runs/commerce --model gpt-6.2-sol
python benchmarks/commerce/analyze.py runs/commerce --model gpt-6.2-sol
python benchmarks/commerce/races.py replay runs/ownership --model deepseek-flash
python benchmarks/commerce/analyze.py runs/ownership --model deepseek-flash
```

Replay executes every recorded decision in a fresh fixture. The analysis checks complete
coverage, grade, input hashes, receipt uniqueness, token charges, and matching live and
replay counts. It writes `analysis.json` and `episodes.csv`. Inspect all assigned episodes
including failures that did not reach the scheduled injection. Report actual exposure
separately. Pair guidance within each template, seed, repetition and service arm. The
normal/fault contrast uses the same principle. Resample entire templates 10,000 times
for a descriptive 95% interval when at least five templates provide varied differences.
Repeated samples share prompts. Treating them as independent tasks exaggerates precision.
A model alias may change over time. Offline replay reproduces logged actions only.

## Exploratory follow-up

The optional follow-up holds the original data fixed. Delayed checkout templates add
an operation guard. Private refund templates receive one clarification about the ledger
interface. Analyze these variants separately. Their selection is informed by observed
failures. They cannot serve as a new holdout.

```bash
python benchmarks/commerce/followup.py prepare runs/commerce runs/followup
python benchmarks/commerce/followup.py fixed runs/commerce runs/followup --model deepseek-flash
python benchmarks/commerce/followup.py live runs/commerce runs/followup --model deepseek-flash --cap-cents 185
python benchmarks/commerce/followup.py replay runs/commerce runs/followup --model deepseek-flash
python benchmarks/commerce/analyze.py runs/followup --model deepseek-flash --parent runs/commerce
```

Only the live command above incurs API costs. Fixed replay keeps later decisions unchanged
even when responses differ. Live follow-up allows the model to respond to changed evidence.

[GuardedCommerce](../src/resolvelab/guarded_commerce.py) checks an accepted operation by
order, reference and verb under the commit lock. Matching retries return the existing
pending or committed receipt and payload changes conflict. The guard depends on one
intent per reference and operation. It is an optional in-memory sandbox mechanism.
Deployments need durable business identifiers and transactional enforcement across
workers, including recovery after restarts. This experiment cannot establish those
guarantees for an external service.

## Exploratory ledger lookup

A separate post-run panel retains the 48 race tasks, prompts, seeds and outcomes.
Successful ledger reads additionally return the target reference, number of accepted
entries with that reference and their IDs. This is a projection of the same public
ledger. A 503 exposes no additional state. Compare both improvements and regressions
against the original race panel. Only the live step below uses hosted inference.

```bash
python benchmarks/commerce/lookup.py prepare runs/lookup
python benchmarks/commerce/lookup.py live runs/lookup --model deepseek-flash --cap-cents 110 --workers 5
python benchmarks/commerce/lookup.py replay runs/lookup --model deepseek-flash
python benchmarks/commerce/analyze.py runs/lookup --model deepseek-flash
```
