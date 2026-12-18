# Security

## Safe testing

Run ResolveLab only with disposable services, synthetic records and trusted scenario
files. The refund shop and CaseDesk run on loopback. The workbench and fault proxy
have no authentication. Keep them on loopback and off public networks. A proxy can
forward real writes to its upstream. Replay sends them again. Reset state before
replay and verify the upstream and `allow_hosts` entries first.

A Python agent and pytest fixture run code with your process privileges. Isolate
untrusted code in a separate environment without credentials. A proxy sees only
requests routed through it. The local SQLite recovery examples cover one machine.

## Data handling

- Keep secrets out of task text, scenarios, command-line options, model names and URLs.
  Use `probe_headers` to name environment variables. For custom OpenAI-compatible
  endpoints, explicitly select a dedicated credential with `api_key_env`.
- The proxy forwards credentials to the selected service. It masks known secret
  headers, configured `redact_headers` and common structured credential fields in
  logs. A masked query or JSON payload invalidates the episode for grading and replay.
  Free text, opaque bodies, paths and custom fields may still contain sensitive data.
- Model providers can receive tasks and service observations. Keep full episode logs,
  traces, prompts, model outputs and detailed proxy reports private. Review even
  compact CI outputs for identifying scenario names. Avoid secrets on untrusted PRs.
- A digest detects changes to trusted evidence. Anyone able to replace both a trace
  and its report can also replace the digest. Use verified sources.

## Private disclosure

Please report a vulnerability privately through
[GitHub security advisories](https://github.com/Ta0p1/ResolveLab/security/advisories/new)
rather than a public issue. Useful reports include:

- a way for an episode, a model output or a ticket's text to reach outside the sandbox
  (files, network, other processes);
- a model provider that could leak an API key into a report, a trace or a log;
- a way for a policy to read hidden episode state (fault flags, expected records) that the
  grader relies on.

For grading errors confined to synthetic episode results, use the "Grader or result
concern" issue form. Remove credentials, private records and raw logs from public reports.
