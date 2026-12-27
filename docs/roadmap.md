# Roadmap

## v0.1 — Executable baseline

- Local workbench, Ollama integration, nine typed tools.
- Ten synthetic fault families with isolated persisted datasets.
- Independent data and permission checks.
- Durable traces, idempotency receipts and interrupted-run recovery.
- Reproducible offline and local-model measurements.

This release establishes the system and evidence. It does not claim training,
generalization, production deployment or external users.

## v0.2 — Composition holdout and first local SFT

Delivered: bounded inference recovery for truncated tool decisions; frozen
train/dev/test compositions; verified scripted training data; action-only LoRA;
development-loss checkpoint selection; paired base/SFT evaluation; failure traces;
GPU-free executable evidence replay; experiment view and reproduction protocol.

The scope is one model, one training seed and one synthetic service. Public test
results are an initial experiment, not evidence of broad agent capability. The
first test manifest must not become a tuning target while still called held-out.

## v0.3 — HTTP adapter and controlled decision evaluation

Delivered: a second service with actual HTTP transport, pagination, optimistic
concurrency and mid-task permission changes; a fresh registered composition holdout;
static tool-schema constrained baselines with shared one-shot prompting; a larger
1.7B baseline; three LoRA seeds with independent checkpoint selection; complete
HTTP traces, failure accounting and GPU-free evidence replay.

This is a synthetic backend, not a commercial SaaS integration. The CaseDesk model
is trained for its own contract; this is not zero-shot transfer from the sync model.
The HTTP backend's receipts are process-local, without restart durability.

## v0.4 — Self-review and a controlled DAgger study (released as 0.4.0, 2026-10-29)

Delivered: a review of v0.3 against its own traces and a counterfactual showing the v0.3
adapters copied the demo's layout; an independent-record benchmark with stratified target
slots, decoy shapes and held-out wording; an off-policy-safe teacher with replay-verified
labels; grader v2; a registered DAgger vs size-matched behaviour-cloning comparison (98.3% vs
90.8%, +7.5 pp, CI [1.9, 13.3]); stronger in-context and thinking-mode baselines (neither
helped); test lock and a GPU-free verifier that re-derives every DAgger label.

## v0.5 — Transfer to unseen API dialects (released as 0.5.0, 2026-11-04)

- `resolvelab casedesk` and model providers (local Transformers, Ollama, OpenAI-compatible
  servers, Claude), so a model served by any of these can be evaluated on the registered
  benchmark.
- `CaseDeskEnv`: the same service, budget and grader as a step-wise environment with a
  verifiable reward.
- Contribution workflow: PR and issue templates, pre-commit, Dependabot, security policy.
- Generated API dialects and the tooling for a transfer study: assignment, dialect-aware
  constrained policy, training rows, evaluation, lock, GPU-free audit and analysis.
- The v0.5 transfer study: [registered protocol](dialect-transfer-protocol.md) and
  [results](../artifacts/v0.5/RESULTS.md). Training across dialects helps on unseen contracts,
  DAgger helps most, and `dagger-multi` fails the registered safety limit against its control.
- Audits that replay on hash-checked snapshots of the locked source, so files no study ran can
  be maintained without touching a lock.

## Direction from 0.6: reliability testing for agents on real APIs

Through v0.5 ResolveLab answered research questions on one synthetic service. The method is
what carries over: inject the failures that change the correct next action, and grade the
agent from the system's state and the request log rather than from its claim. From 0.6 the
work makes that method usable on services other than CaseDesk, while studies keep the
registration, lock and audit rules above.

### 0.6 — Fault proxy and declarative grading (0.6.0)

- A fault proxy that runs in front of any HTTP service and injects rate limits, precondition
  conflicts, lost acknowledgements and revoked permissions, with a declarative grader over
  state snapshots and the request log ([design and usage](fault-proxy-design.md)).
- Acceptance test, passed: CaseDesk behind the proxy reproduces grader v2's verdict and failure
  category on all 960 in-scope published v0.4 test episodes. The 0.7 work below extends that scope.
- Durable recovery: persisted idempotency receipts, crash injection between commit and
  response, process restart and multi-worker races, for CaseDesk as `resolvelab.durable`, with
  an exactly-once grader on top of grader v2 ([durable recovery](durable-recovery.md)).
- Concurrent model evaluation, verified resume and offline CI checks with optional action replay.
- A disposable refund sandbox, Python test helper, pytest fixture, JSON and JUnit output,
  a [pull request example](../examples/github-actions.yml) and [release checks](release.md).

### 0.7 — CI for agents that write to HTTP services

- [Offline validation and isolated suites](suites.md), per-rule coverage, stable scenario
  identities and explicit failure, invalid and skipped outcomes.
- CaseDesk concurrent operators and parity across all 16 published arms and 120 test cases.
- A separately installed Python agent, an inventory example and release checks.
- [Hosted model pilot and paired task controls](model-pilot.md). Publish measurements only
  after validating the interface, locking configurations and reviewing traces.
- [Commerce recovery](commerce.md) and [PostgreSQL checks](postgres-commerce.md)
  cover uncertain outcomes, worker loss and concurrent retries.

### 0.8 — Recovery across agent handoffs and service boundaries

The [source pilot](handoff.md) separates the executor, payments and inventory,
restarts after interrupted writes and compares four ways to continue a fixed history.
Its independent audit checks final effects, authorization and the evidence for completion.

The [live study](relay.md) adds model-generated sender decisions and notes,
same-model continuation controls, two key lifetimes, five independent executor switches,
irrecoverable partitions, stale lease holders and partial multi-site releases.

The [multi-host study](continuity.md) crosses three independently generated
source draws with two interfaces and three message formats. It reads the
authority clock and per-intent ledger and recovers warehouse receipts. Eight
additional task families compare one and two ownership transfers.

The [three-operator study](chain.md) holds the middle action fixed across
eight model sequences. It adds absolute authorization times, a read-only
event format, concurrent transactions and isolated link interruptions.
The primary treatment missed the 95% recovery target. The exploratory
dialogue format reached it overall and missed it in four sequences.

The [held-out replication](replication.md) froze dialogue as the primary
interface and interleaved both arms. All eight sequences reached 72/72.
All 48 matched gains involved a last-chance write and a Flash receiver.
Both source formats dispatched all 216 approved requests. The structured
format also deferred on all 72 negative probes. The isolated bank drill
found a missing write with FULL synchronization and passed four subsequent
guest restarts with EXTRA on the same type of test volume.
The [two-machine replay](replication.md#two-machine-replay) matched all
1,728 path rows and 108 control pairs with inventory on a separate laptop.
A dedicated ledger guest passed four more cold starts with that peer.

- Vary message role, event position and clock placement independently. Check
  whether the effect persists when another read is required for safety.
- Add source cases that distinguish the dispatch formats, including partial
  authority and a valid intent with an existing posting. Test intermediate
  actions where checking status alone cannot establish a safe continuation.
- Split time, deduplication disclosure, intent lookup and receipt lookup into
  independent treatments. Vary clock offsets separately from the domain.
- Vary takeover time independently of the number of transfers. Test a
  larger set of unfamiliar task families with different authority windows.
- Reverse the host roles, restart the inventory host during a committed
  release and measure recovery after a real LAN interruption. Separate
  filesystem effects from VM restarts and hardware power loss.
- Verify the outcome after human review. The experiment currently ends at a
  recorded review ticket.

### Further integration work

- Evaluate multiple hosted and open-weight models. Recruit external maintainers for usability trials.
- Explore stale reads, partial pages, injected text, concurrent reservations, MCP and native tools.

### Future training on verified data at larger scale

- Teacher labels from a strong model, kept only when the grader verifies the continuation, to
  replace the hand-written runbook where none exists.
- Larger trained models than 0.6B, and RL on the step-wise environments now that the reward
  is grounded in server state.
- OpenEnv and verifiers packaging of the environments.

### Studies

Registered studies continue alongside, one at a time:

- Safety after transfer: `dagger-multi` still claims success on partial matches and commits
  wrong values in unseen dialects ([results](../artifacts/v0.5/RESULTS.md)). A study can target
  those states directly, on a fresh test pool; the v0.5 result is not reinterpreted.
- A token-matched control and more DAgger iterations, if the v0.4 effect is to be sized
  rather than only detected.

## Later

- Integrations with real SaaS sandboxes, with authentication, least-privilege scopes and
  cleanup.
- vLLM-specific serving checks beyond the OpenAI-compatible provider.
- Public reproducibility reports from outside contributors.
