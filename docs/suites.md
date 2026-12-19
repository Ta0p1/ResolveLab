# Use ResolveLab as a CI check

The 0.7 candidate adds two commands. Until it ships, install the checkout with
`python -m pip install -e .`. For an installed wheel, run the following outside
the checkout with [my_agent.py](../examples/my_agent.py) in the current directory.

```bash
resolvelab init
resolvelab validate scenarios/ --strict
python -m resolvelab suite scenarios/ --agent my_agent:duplicate --strict --output runs/failing.json --junit runs/failing.xml
python -m resolvelab suite scenarios/ --agent my_agent:agent --strict --output runs/check.json --junit runs/check.xml
```

The first suite returns 1. The shop processed the first request before the proxy returned
502. Retrying with a different key adds another refund. The corrected agent reuses the
key, verifies the order and exits 0. The shop ledger confirms one refund of 10.

## Isolate a case

```bash
python -m resolvelab suite scenarios/ --case refund-lost-ack --agent my_agent:agent --strict --seed 4 --timeout 30 --suite-timeout 120
```

A directory collects JSON, YAML and YML recursively in sorted path order. A text
manifest with the `.txt` suffix lists one path per line relative to the manifest.
Blank lines and lines starting with # are ignored. A single scenario is also valid.
Choose unique scenario names. A repeated name invalidates every occurrence.
`--repeat N` repeats the same seed in fresh workers. The report distinguishes repeats
by a zero-based index. Validation runs before any agent is loaded. It reads files,
checks selectors, rules and host policy, and never connects to the service. It cannot
verify actual credentials, reachability or fault exposure.

Use a fresh process for each case. The suite does this automatically, including agent
import and sandbox startup in the case timeout. The default is 60 seconds per case and
600 for the whole suite. `timeout` in YAML controls upstream HTTP timeouts. `max_steps`
limits model decisions. `max_requests` limits business requests, excluding control
endpoints and probes. Exceeding the request limit invalidates the run.

A worker owns its loopback servers. It is a trusted process with access to your files
and environment. Do not run untrusted agents or spawn detached processes. Suite workers
run serially. External test services require both `--agent module:function` and
`--reset module:function`. The reset function receives the validated upstream URL,
restores a disposable fixture, checks its initial state and must return the boolean
`True`. Supply a service-specific reset. Never point a suite at production.

## Require specific fault evidence

```yaml
faults:
  - id: refund_ack_lost
    kind: lost_ack
    required: true
    match: {method: POST, path: /orders/7/refund, occurrence: 1}
```

Strict mode requires explicit `faults` (use `[]` for a control), unique IDs, boolean
`required` and at least one independent assertion that applies to the expected outcome.
Legacy rules without IDs get positional names, and default to optional. Use
`required: false` when an earlier legitimate decision can prevent exposure.
`exactly_once` checks at most one inferred operation. Pair it with `expected_state` to
prove the result. JSON booleans differ from numbers. Duplicate keys, including YAML
merges that override keys, invalidate a scenario. Rerun affected source documents.
Old logs cannot restore overwritten assertions.

The single-check format remains `resolvelab-check/1`. Each entry of `coverage` lists
request numbers matching the predicate before occurrence and trigger filters, actual
injection sequences, and the final HTTP status delivered for each injection. A real
upstream 502 alone counts as zero injections. A missing required rule fails the check,
preserves `business_passed`, and appears in `missing_required`. A business failure takes
priority. Offline grading uses fault metadata from the recorded run even when given
replacement grading rules. Headers retain the original grader revision when available.

## Interpret the report

| Exit | Gate | Meaning |
|---|---|---|
| 0 | PASS | All selected cases passed |
| 1 | FAIL | Business assertion failed or required fault missing |
| 2 | INVALID | Execution, evidence, configuration or collection error |

Check `format == "resolvelab-suite/1"`, `complete`, the exit code, and the expected
case list. Empty or missing selections produce a collection error. The suite writes
a pending checkpoint and replaces the JSON and JUnit files after each result.
Independent cases continue after a failure or invalid case. An interrupted worker or
suite timeout leaves later cases skipped. Each case has one JUnit test with separate
failure, error and skipped elements. The four counts sum to `collected`.

Keep reports outside the scenario directory. Upload only compact JSON and JUnit after
checking that file names and scenario and fault IDs are public. Detailed logs, prompts
and model actions can contain payloads. `proxy grade` reads a private log offline.
Replays and reruns can issue writes. `definition_sha256` includes explicit parameters
and the declared upstream while `scenario_sha256` includes the resolved port. Compare
definitions with the same seed and grading revision. A missing historical definition
digest is unknown. See the [security policy](../SECURITY.md).
