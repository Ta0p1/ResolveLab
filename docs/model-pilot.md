# Hosted model integration check

`resolvelab pilot` previews twelve fixed CaseDesk episodes offline. Eight come from dev
and four from train_core. The latter exercise lost acknowledgements and another
operator completing the change. No public test items enter the pilot. These synthetic
tasks test interface compatibility and recovery behavior. Do not rank models from them.

The live path is for a maintainer who has checked the linked organization, remaining
promotional credit, expiry, concurrent usage, current [prices](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
and project permissions. Use a restricted key for Chat Completions through
`OPENAI_API_KEY`. Keep it outside the repository. Never send credentials as model options.

```bash
resolvelab pilot
```

Only after verifying credit, supply `--live --grant-cents N --budget-cents B --output runs/private/pilot.json`
with integer US cents, a new output path and a positive limit up to half the verified
grant or $4, whichever is less. `--limit 1` selects just the first task.
There is no automatic credit lookup or billing lock. The provider can charge paid
balances after a grant expires or is exhausted. Do not use stale balance information.

The harness uses GPT-6.2 Sol, low reasoning effort, Chat Completions, the portable JSON
action schema, up to 24 decisions per task and 1,536 completion tokens per call.
It runs serially and never retries or substitutes a model. For each short text request
it reserves twice the serialized UTF-8 byte count plus 4,096 input tokens for framing,
and the full output limit. It estimates a conservative upper cost at $5 per million
input tokens including cached tokens and $10 per million output tokens. This estimate
is separate from the provider invoice. Unexpected responses, unavailable usage and
transport errors stop execution with the reservation retained. Checkpoints record
the model returned by the API, cache and reasoning counts, per-call timing, exposure,
actions, failures and denominators. Each valid trajectory is automatically replayed
on a fresh local server. A divergent verdict stops the pilot. Keep these files private. An incomplete run returns
2 and a completed run with a failed task returns 1.

For the refund sandbox `resolvelab demo --model PROVIDER:MODEL` and `resolvelab test`
accept [provider options](models.md). Those commands do not apply the pilot spending
guard. A model receives task and API descriptions, without grader rules.

## Paired task controls

[The paired manifest](../benchmarks/paired-v07.json) defines 30 ticket updates and
30 refunds. Each task runs once without a fault and once with one fault. Ticket
faults cover rate limiting, lost acknowledgement, version conflicts, permission
revocation and concurrent completion. Refunds cover lost acknowledgements and rate
limits. Run `python scripts/check_pairs.py` from a checkout. It verifies scripted
recovery, fault exposure and rejection of immediate success claims in each domain.
This is a local control experiment. There are no model calls.

Before comparing providers, freeze the policy settings, prompts, task manifest and
grader revisions. Report planned, attempted, valid and failed episodes, including
truncations and infrastructure failures. Compare normal and faulted outcomes within
the same task and resample whole pairs for uncertainty. List exposure separately so
faults avoided through a legitimate early finish remain visible. Measure cost per
completed task and total cost per successful task. Keep historical trained-model
studies and new hosted results separate.
