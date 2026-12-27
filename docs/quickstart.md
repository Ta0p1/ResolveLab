# Test an agent against HTTP failures

The refund sandbox starts a fresh shop on loopback for each test. The commands below
use the published package and run locally without a model, API key or payment account.

## Install

Use Python 3.11 or newer. Start in an empty directory with a virtual environment active.

<details>
<summary>Create and activate a virtual environment</summary>

**macOS and Linux** (Bash or Zsh)

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows** (PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

</details>

Install the latest release from [PyPI](https://pypi.org/project/resolvelab/) and run
the first check.

```bash
pip install resolvelab
resolvelab demo --policy same-key
```

Look for `PASS`, one refund (`refunds_committed`) and a total of 10 (`refunded_total`).
The shop accepts two writes but refunds only once. To check the installed version and
location, run `python -m pip show resolvelab`. If your shell cannot find the CLI,
try `python -m resolvelab demo --policy same-key` in the same environment.

## Replay a handoff

Check the installed version with `resolvelab --version`. ResolveLab 0.8 ships
a set of recorded sender and receiver decisions. Run the sample first.

```bash
resolvelab handoff
```

Expect `18 sampled paths only`. The sample tests every fault and interface.
It does not publish a recovery rate. For a full run, allow several minutes
and choose a new report directory.

```bash
resolvelab handoff --full --report runs/handoff --workers 4
```

The CLI starts temporary workers and uses SQLite and loopback sockets. It
compares the results with the published scores and both ordered tables.
On success, inspect `summary.json`, `sources.csv` and `paths.csv`. Exit code
0 means the replay matched, including 48 control paths that failed to
recover. An invalid invocation or verification error returns 2.
See the [protocol and limits](replication.md). Hosted inference and
remote fault injection are separate source workflows.

## Create a scenario

```bash
resolvelab init
resolvelab test scenarios/refund.yaml --output runs/check.json --junit runs/check.xml
```

`init` creates `scenarios/refund.yaml` once and refuses to overwrite it. Edit the file
and repeat only the `test` command. The default `verify` policy reads the order after
the 502. The JSON report records the outcome and the JUnit report contains one test.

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

The CLI and Python helpers work with the base package. To run the same agent under
pytest, install the optional extra in your active environment.

```bash
pip install "resolvelab[pytest]"
```

Register the fixture in your top-level `conftest.py`.

```python
pytest_plugins = ["resolvelab.pytest_plugin"]
```

Save this test as `test_refund.py` beside `my_agent.py`. The fixture raises an assertion
for a failed verdict and returns the full verdict on success.

```python
from my_agent import agent


def test_refund(resolvelab_case):
    result = resolvelab_case("scenarios/refund.yaml", agent)
    assert result["faults"] == {"lost_ack": 1}
    assert result["refunds_committed"] == 1
```

```bash
python -m pytest -q test_refund.py
```

Check that the intended fault fired. An agent may reach a valid outcome without
exercising the recovery path. See the [standalone pytest example](../examples/test_refund.py)
or import `assert_scenario` and `evaluate` from `resolvelab.testing` for use outside pytest.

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

Copy the [GitHub Actions example](../examples/github-actions.yml) to
`.github/workflows/refund.yml` in your project. The example pins the published version and expects `my_agent.py`
and `scenarios/refund.yaml` created with that version. Version 0.7 also supports isolated
suites. For a single case, use

```bash
python -m resolvelab test scenarios/refund.yaml --agent my_agent:agent --output runs/check.json --junit runs/check.xml
```

Install any dependencies your agent needs in the same job. Upload only compact
reports. Never give untrusted pull requests access to service credentials. Reserve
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

## Multiple scenarios in 0.7

Use [strict validation and isolated suites](suites.md) to run a directory or manifest,
require fault exposure and replay one failing case by name. See the
[budgeted pilot](model-pilot.md) for an opt-in GPT run. Upgrade with `python -m pip install -U resolvelab`.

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
