# Documentation

## Test an agent

- [Refund walkthrough, Python and CI](quickstart.md)
- [Install and publish a verified build](release.md)
- [Private data and deployment limits](../SECURITY.md)

## Current study (v0.5, API dialects)

- [Protocol](dialect-transfer-protocol.md): registered questions, arms, decision rules, run log and
  deviations.
- [Results](../artifacts/v0.5/RESULTS.md): test tables, cost of diversity, safety, exploratory failure
  causes, slices, limits.

## Previous study (v0.4, CaseDesk v2)

- [Protocol](casedesk-v2-protocol.md): registered questions, arms, decision rules and the one amendment.
- [Results](../artifacts/v0.4/RESULTS.md): test and dev tables, failure taxonomy, data and training, limits.
- [Self-review of v0.3](v0.3-review.md): what was wrong with the previous headline, and the counterfactual.

## The environments

- [CaseDesk as an environment](environment.md): `reset` / `step` / `state`, reward, pools, fidelity tests.
- [API dialects](dialects.md): generated tool contracts over the same service, faults and grader, for
  transfer experiments.
- [Durable recovery](durable-recovery.md): the same contract on a persisted store in worker processes
  that crash, restart and race; exactly-once grading across restarts.
- [Architecture](architecture.md): the SQLite sync service, the CaseDesk HTTP service and their guarantees.
- [CaseDesk v0.3 protocol](httpdesk-protocol.md) and [model card](httpdesk-model-card.md).
- [Evaluation protocol for the sync service](evaluation.md) and its [model card](model-card.md).

## Design

- [Fault proxy and declarative grading](fault-proxy-design.md): implemented faults, grading rules,
  parity boundaries and planned extensions.
- [Roadmap](roadmap.md): released versions and the direction from 0.6.

## Earlier studies and project notes

- [Study history](history.md): every study, its question, headline, status and evidence.
- [v0.2 post-training protocol](post-training.md) and [development log](experiments.md).
- [Workbench demo script](demo.md) · [Roadmap](roadmap.md).

## Using the benchmark

- [Evaluate your own model](models.md): `resolvelab casedesk`, providers, options and comparability.
