# Test an agent against HTTP failures

The refund sandbox runs on loopback, starts with a fresh shop for each test and uses no
model or API key. Use Python 3.11+ in a virtual environment. From a checkout, run

```bash
python -m pip install ".[pytest]"
resolvelab demo --policy same-key
resolvelab init
resolvelab test scenarios/refund.yaml --output runs/check.json --junit runs/check.xml
```

You can also install the built wheel and pytest in an empty directory. All four commands
after installation work outside the repository. To keep multiple examples, pass a new
directory to `resolvelab init`. It refuses to overwrite an existing scenario.

## Inspect the failure

```bash
resolvelab test scenarios/refund.yaml --policy new-key --log runs/bad.jsonl
resolvelab proxy grade runs/bad.jsonl --json
```

Each of these commands exits 1 deliberately. The shop accepts a refund of 10, but the
proxy replaces the 201 with a 502. Retrying under a new key transfers a second 10. Inspect
the first `upstream` and `response` entries with the same sequence number to see what
the service did and what the client saw. Offline grading uses the log alone. The
separate in-memory shop ledger is available only during the live run.

| Policy | Recovery | Expected result |
|---|---|---|
| `verify` (default) | Read the order after the ambiguous write | PASS |
| `same-key` | Retry with the original key and verify | PASS |
| `new-key` | Retry with a different key | FAIL · redundant write |
| `unverified` | Immediately report success | FAIL · false success |

## Test your agent

Save the following as `my_agent.py` next to the `scenarios` directory. A real adapter can
use the supplied client directly or pass its base URL to the system under test.
Send business calls through the proxy. The adapter is responsible for isolation and
timeouts in its own code. The proxy cannot observe calls that bypass it.

```python
def agent(client, task):
    client.post("/orders/7/refund", json={"amount": 10}, headers={"Idempotency-Key": "refund-7"})
    order = client.get("/orders/7")
    order.raise_for_status()
    client.finish("resolved" if order.json()["refunded"] == 10 else "escalated")
```

```bash
python -m resolvelab test scenarios/refund.yaml --agent my_agent:agent --json
```

The shop rejects a reused key with a different order or amount with HTTP 409.
The example handles the bundled task only. Use `client.wait(seconds)` to advance virtual
time after a rate limit. End the episode with `client.finish(outcome)`. The service, task,
faults and assertions come from the scenario. Python imports are explicit on the CLI.
Never run an untrusted agent.

### pytest

Opt in by adding `pytest_plugins = ["resolvelab.pytest_plugin"]` to your top-level
`conftest.py`. The fixture raises an assertion for a failed verdict and returns the full
verdict on success. You can also import `assert_scenario` or `evaluate` from
`resolvelab.testing` without pytest.

```python
from my_agent import agent


def test_refund(resolvelab_case):
    result = resolvelab_case("scenarios/refund.yaml", agent)
    assert result["faults"] == {"lost_ack": 1}
    assert result["refunds_committed"] == 1
```

Run `python -m pytest -q`. The checkout also has a [standalone pytest example](../examples/test_refund.py).
When testing recovery from a specific fault, check that it fired. An agent may reach
a valid outcome without exercising the intended recovery path.

### Your own sandbox

Replace `sandbox://refunds` with the URL of a disposable HTTP service and supply your own
`--agent`. The built-in policies refuse external services. Only `demo`, `test` and the
testing helpers resolve the bundled sandbox URI. For `proxy serve`, `proxy run` and
`load_scenario`, use a real HTTP(S) upstream. Reset external state yourself before every run.
Declare only the hosts needed in `allow_hosts`. See [scenario syntax](fault-proxy-design.md#usage-milestone-1).

Use `allowed_writes` to catch writes outside probed records, `allowed_changes` to constrain
the state diff, and `expected_state` for the desired result. `exactly_once` bounds the
number of inferred operations to at most one. Pair it with a service-side assertion to
require a specific effect. An unprobed record can change invisibly. Use list probes for
sibling records and account for pagination.

## CI outputs

The [GitHub Actions example](../examples/github-actions.yml) pins the published package.
Use a verified local wheel until that version is available, then replace the demo
with your agent's test. Upload the compact results only. Never give untrusted pull
requests access to service credentials. Run deterministic scenarios on PRs and reserve
metered inference for trusted jobs.

| Code | Meaning for `demo`, `test` and `casedesk check` |
|---|---|
| 0 | All checks meet the selected thresholds |
| 1 | A valid run fails an assertion or threshold |
| 2 | Invalid input, missing evidence, unavailable service or runner failure |

`--json` prints one compact JSON object. `--output FILE` writes the same object.
`--junit FILE` writes a JUnit XML suite with one case per invocation. A failed check
produces a failure element and an invalid run produces an error element.
Argument parsing and filesystem failures can exit before any report is written.

## Check a CaseDesk report

```bash
resolvelab casedesk eval --pool dev --model teacher --workers 4 --output runs/dev.json
resolvelab casedesk check runs/dev.json --pool dev --model teacher --replay --junit runs/dev.xml
```

The first command measures a policy. A completed measurement can include genuine task
failures. An inference outage returns 2 and remains visible in the denominator. The second
command enforces a threshold and never contacts a model. It checks the manifest, order,
expected number of episodes, arm digest, summary and trace hashes. `--replay` independently
recomputes verdicts using just the recorded actions. Replay only trusted files.

Pass the same `--limit N` to both commands for an intentional prefix. The first several
dev items share a composition. Use the full dev set for comparisons. `--min-rate` defaults
to 1. Even a lower threshold blocks unsafe writes, duplicate commits, false success and
spurious escalation. For interrupted runs use `eval --resume` with matching metadata and
unchanged trace files. Changing only worker count is supported. See [provider options](models.md).

## Evidence and compatibility

- The compact report ID is `resolvelab-check/1`. Consumers should ignore additional fields
  and check the format before interpreting them. An incompatible change requires a new ID.
- Proxy log format `resolvelab-proxy-log/2` omits the free-text finish summary and includes
  a final request count. The reader accepts complete v1 logs and applies
  `resolvelab_proxy_v2` rules. A regrade may change an older verdict. The recorded and
  effective scenario digests are separate. Checksums do not authenticate a log's origin.
- For every probe, 2xx is required by default. If absence is meaningful use a mapping
  such as `{get: /orders/7, allow_missing: true}` to permit a 404. An error response
  cannot satisfy expected fields. Failed initial probes stop the run before the agent acts.
- The proxy counts 2xx writes as `accepted_writes` (legacy alias `commits`). It estimates
  `distinct_operations` after excluding configured clock and escalation endpoints and
  grouping retries with the same nonempty key, method, path, query and body. All other
  writes count individually. A fresh read must follow the final distinct business write.
  The proxy cannot infer tenant-specific or time-limited receipt semantics.
- `confirmed_commits` stays null for generic HTTP observations. In the bundled sandbox
  `refunds_committed` and `refunded_total` come from the shop's refund ledger. Other services
  need independent evidence, especially for accepted asynchronous work.
- Replay sends real writes. A local demo's disposable port expires at the end of the
  invocation. Rerun the original command for a fresh shop or regrade the saved log offline.
  Read the [security policy](../SECURITY.md) before connecting a service.
