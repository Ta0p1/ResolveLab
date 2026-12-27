# ResolveLab

Test whether an agent recovers safely when an API accepts a write and returns an error.
ResolveLab runs a local HTTP fault proxy, captures state before and after the task, and
checks the agent's actions against rules you define.

## Quickstart

Use a virtual environment with Python 3.11 or newer. The package includes a local
refund sandbox. No model, API key or payment account is required.

```bash
pip install resolvelab
resolvelab demo --policy same-key
```

The shop processes a refund of 10, but the agent receives HTTP 502. It retries with
the same idempotency key. The shop records one refund and the check passes.

Change the key to trigger a duplicate refund. **This command intentionally exits 1**
with `redundant_write` and a total of 20.

```bash
resolvelab demo --policy new-key
```

## Replay three-operator handoffs

Run `resolvelab handoff` to sample 18 recorded paths across nine fault
conditions and two handoff formats. To reproduce the full comparison in
a new output directory, run

```bash
resolvelab handoff --full --report runs/handoff
```

The installed CLI verifies 1,728 paths using local processes and temporary
SQLite stores. It compares two CSV tables and a JSON score summary with
the published results. The [recorded decisions and protocol](https://github.com/Ta0p1/ResolveLab/blob/v0.8.0/docs/replication.md)
cover eight sequences of GPT-6.2 Sol and DeepSeek Flash. No provider requests
are made. A successful replay includes the original control failures.

## Test your agent

Create a scenario and run the default verification policy to generate JSON and JUnit
reports.

```bash
resolvelab init
resolvelab validate scenarios/ --strict
resolvelab suite scenarios/ --strict --output runs/check.json --junit runs/check.xml
```

Follow the [Python agent walkthrough](https://github.com/Ta0p1/ResolveLab/blob/main/docs/quickstart.md#test-your-agent)
to supply your own `--agent module:function`. For the optional pytest fixture, run
`pip install "resolvelab[pytest]"`.

## PostgreSQL recovery checks

Install `pip install "resolvelab[postgres]"` for the optional
[commerce sandbox](https://github.com/Ta0p1/ResolveLab/blob/main/docs/postgres-commerce.md).
Set `RESOLVELAB_POSTGRES_DSN` to a disposable PostgreSQL database, then run
`resolvelab commerce check` to test process crashes and concurrent retries. The
command creates a dedicated schema. It uses synthetic orders and no model keys.

## Scope

Use synthetic, resettable environments. Detailed traces can contain request and response data.
The refund sandbox checks its own ledger. On other APIs, HTTP status alone cannot establish
how many writes were persisted.

[Quickstart](https://github.com/Ta0p1/ResolveLab/blob/main/docs/quickstart.md) ·
[GitHub Actions](https://github.com/Ta0p1/ResolveLab/blob/main/examples/github-actions.yml) ·
[中文指南](https://github.com/Ta0p1/ResolveLab/blob/main/README.zh-CN.md) ·
[Source](https://github.com/Ta0p1/ResolveLab) ·
[Research and reproducibility](https://github.com/Ta0p1/ResolveLab/blob/main/docs/README.md) ·
[Security](https://github.com/Ta0p1/ResolveLab/blob/main/SECURITY.md)
