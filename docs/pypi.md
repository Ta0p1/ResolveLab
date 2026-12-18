# ResolveLab

Test whether an agent recovers safely when an API accepts a write and returns an error.
ResolveLab runs a local HTTP fault proxy, captures state before and after the task, and
checks the agent's actions against rules you define. Requires Python 3.11 or newer.

```bash
python -m pip install "resolvelab[pytest]"
resolvelab demo --policy same-key
resolvelab demo --policy new-key
```

Both commands simulate a lost acknowledgement after a refund. The first retries with
the original idempotency key and refunds 10 once. The second intentionally fails
with exit code 1 after refunding 20. No model, API key or external service is needed.

```bash
resolvelab init
resolvelab test scenarios/refund.yaml --output runs/check.json --junit runs/check.xml
```

Use synthetic, resettable environments. Detailed traces can contain request and response data.
The refund sandbox checks its own ledger. On other APIs, HTTP status alone cannot establish
how many writes were persisted.

[Guide and pytest fixture](https://github.com/Ta0p1/ResolveLab/blob/main/docs/quickstart.md) ·
[Source](https://github.com/Ta0p1/ResolveLab) ·
[Research and reproducibility](https://github.com/Ta0p1/ResolveLab/blob/main/docs/README.md) ·
[Security](https://github.com/Ta0p1/ResolveLab/blob/main/SECURITY.md)
