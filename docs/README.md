# Documentation

Start with [strict suites](suites.md), [model evaluation](model-pilot.md) or
[offline handoff replay](quickstart.md#replay-a-handoff).

## Start with the PyPI package

In a Python 3.11+ virtual environment, install [ResolveLab](https://pypi.org/project/resolvelab/)
and run the local refund check.

```bash
pip install resolvelab
resolvelab demo --policy same-key
```

- [Install and inspect the refund scenario](quickstart.md) · [中文指南](../README.zh-CN.md)
- [Connect a Python agent](quickstart.md#test-your-agent) · [Use pytest](quickstart.md#pytest)
- [Run in CI and interpret exit codes](quickstart.md#ci-outputs) · [GitHub Actions example](../examples/github-actions.yml)
- [Private data and deployment limits](../SECURITY.md)

## Work from source

- [Set up a development checkout](../CONTRIBUTING.md)
- [Replay the published CaseDesk traces](../README.md#replay-a-published-casedesk-episode)
- [Build, verify and publish a release](release.md)

## Recovery after handoffs (v0.8)

- [Fixed-prefix handoffs](handoff.md) and [live sender experiments](relay.md)
- [Multi-host recovery](continuity.md) and [three-operator comparisons](chain.md)
- [Held-out replication, two-machine replay and cold boots](replication.md)

## API dialects (v0.5)

- [Protocol](dialect-transfer-protocol.md): registered questions, arms, decision rules, run log and
  deviations.
- [Results](../artifacts/v0.5/RESULTS.md): test tables, cost of diversity, safety, exploratory failure
  causes, slices, limits.

## Previous study (v0.4, CaseDesk v2)

- [Protocol](casedesk-v2-protocol.md): registered questions, arms, decision rules and the one amendment.
- [Results](../artifacts/v0.4/RESULTS.md): test and dev tables, failure taxonomy, data and training, limits.
- [Self-review of v0.3](v0.3-review.md): what was wrong with the previous headline, and the counterfactual.

## The environments

- [Commerce recovery](commerce.md) · [Hosted evaluation](commerce-results.md) · [PostgreSQL crash and concurrency checks](postgres-commerce.md)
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
