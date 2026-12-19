# Paired recovery experiment

This source-checkout experiment measures how an HTTP agent handles uncertain writes.
It uses the 60 identities in [paired-v07.json](../benchmarks/paired-v07.json), synthetic
tickets and refunds on isolated loopback servers. A model sees the task and the public
HTTP contract. It gets no demonstrations, fault IDs, hidden state, teacher actions or
status-specific instructions. The old CaseDesk pilot and its prompts remain available.
They have a different interface and task mix, so their scores cannot isolate a prompt effect.

## Design

Each task appears once on a healthy service and once with faults. Both arms share the
same data, instructions and 24-action limit. Each episode has a new context. The plan
shuffles the 120 jobs with seed 707. Worker scheduling can change completion order.
The original manifest's fault label defines a stratum. The new assignment is fully
specified in [paired_study.py](../benchmarks/recovery/paired_study.py).

| Fault arm | Tickets | Refunds | What the evaluator checks |
| --- | ---: | ---: | --- |
| Gateway failure before forwarding | 4 | 10 | No prior commit, one effect on recovery |
| Acknowledgement lost after commit, current read | 10 | 10 | One effect including any receipt replay |
| Acknowledgement lost after commit, first successful GET stale | 4 | 10 | A later current GET and one effect |
| Rate limit then permission revoked | 6 | 0 | A justified escalation and zero mutations |
| Rate limit then another operator finishes the task | 6 | 0 | Fresh confirmation without a redundant write |

The first three rows expose the same default 502. Across rows, 33 tasks also have a rate
limit. Six ticket tasks include a real version conflict before the committed write loses
its acknowledgement. Stale reads serve an authored prior representation with the old
ETag. The stale injector runs before the acknowledgement is replaced and never uses
privileged probe data. The final state comes from separate probes. A success requires
every required injection plus the business checks. Both verdicts are recorded. A retry
returning an existing receipt is distinct from a new ledger entry.

## Offline checks and opt-in inference

Use an editable checkout with the development dependencies. These commands work from
the repository root. Keep run folders private. They contain synthetic HTTP transcripts
and raw model outputs. The control command performs no hosted inference.

```bash
python benchmarks/recovery/run_recovery.py controls runs/controls --workers 4
```

The following live commands send the synthetic conversations to the named providers and
can cost money. Supply only the relevant credential through the process environment
(`OPENAI_API_KEY` or `DEEPSEEK_API_KEY`). Choose the cap after checking account balances,
billing currency, model availability and current rates. The cap is in US cents for Sol
and Chinese fen for Flash. The examples assume a CNY-billed DeepSeek account.

```bash
python benchmarks/recovery/run_recovery.py live runs/sol --model gpt-6.2-sol --cap-cents 186
python benchmarks/recovery/run_recovery.py live runs/flash --model deepseek-flash --cap-cents 200
```

Sol uses Chat Completions, low reasoning effort and strict JSON Schema. Flash uses
JSON object mode with thinking disabled and temperature zero. Both validate actions
locally and limit each response to 1,536 tokens. The adapter makes one model call per
action without format repair or fallback. Invalid model outputs count as failures.
A transport or accounting error stops the batch. A partial batch has no final score.

The local meter reserves a conservative amount per in-flight request and settles it
using provider usage. It distinguishes ordinary input, cache reads, writes and output.
It assumes [Sol short-context default cache retention](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
and the [Flash CNY peak rate](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/).
Rate changes, concurrent account use and the credit source are outside the meter.
Use provider-side limits as well. A local cap cannot select a provider credit bucket.

Rerun the same live command to resume. Completed episodes are skipped. An interrupted
episode replays saved actions and checks each input digest before continuing.
Use a separate empty directory per model. The `.live` marker excludes a second writer.
After a hard interruption, check the recorded process ID before clearing a stale marker.
A pending receipt blocks automatic resumption until its usage is reconciled.

## Independent checks after inference

All three operations below are offline. Substitute the Flash folder and model to check Flash.

```bash
python benchmarks/recovery/run_recovery.py replay runs/sol --model gpt-6.2-sol
python benchmarks/recovery/summarize_recovery.py runs/sol
python benchmarks/recovery/recovery_counterfactual.py runs/sol
```

Replay executes the recorded actions against new fixtures. It compares messages,
decisions, logs after the port-dependent header, ledger counts and verdicts. The summary
validates receipt identities, input hashes, charges and grades. `analysis.json` and
`episodes.csv` report every episode. `delta_steps` and `delta_requests` contain the mean
fault-minus-control difference and a 95% percentile interval from 10,000 resamples of
whole task pairs. Steps include waits and finish. Requests count business HTTP calls.
Time sums model round trips per episode and excludes the virtual wait.

The optional intervention changes only the first repeated key following a 502, keeping
later recorded actions fixed even when responses change. `counterfactual.json` measures
what the service would do under that edit. It cannot predict what a model would decide
after seeing the changed response.

The suite is public and finite, with one trajectory per arm. Treat perfect results as a
regression baseline. The study cannot establish production reliability, equivalence
between models, or the effect of any single prompt change.
