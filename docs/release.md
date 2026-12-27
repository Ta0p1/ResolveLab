# Release a verified distribution

The [release workflow](../.github/workflows/release.yml) is manual. Its default target
`verify` builds and checks artifacts without publishing. Branch pushes and ordinary CI
never publish. A release run builds the wheel from the source distribution once, then
uses those files throughout that run.

## Publishing configuration

1. Check that the GitHub environments `testpypi` and `pypi` restrict deployment to
   release tags and that `pypi` requires approval.
2. Check the existing trusted publisher on [TestPyPI](https://test.pypi.org/project/resolvelab/)
   and [PyPI](https://pypi.org/project/resolvelab/). Both use the repository
   `Ta0p1/ResolveLab` and workflow filename `release.yml`. Match the environment
   to the index (`testpypi` or `pypi`).
   See the [PyPA guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/).
3. Only publishing jobs receive OIDC permission. They download the checked artifact
   without checking out or executing project code. No permanent upload token is needed.

## Preflight

From a clean checkout on Python 3.11+, replace `0.8.0` in these examples with the
version being released. Keep the version pin in the [Actions example](../examples/github-actions.yml)
on a published release until production verification passes.

```bash
python -m pip install -c constraints.txt -e ".[dev]" twine
python -m pytest -q
python scripts/check_docs.py
python scripts/check_isolation.py
python scripts/check_pairs.py
python scripts/check_proxy_parity.py --output runs/parity.json
python -m build --outdir .local/release-dist
python -m twine check --strict .local/release-dist/*
python scripts/check_distribution.py .local/release-dist --tag v0.8.0
python scripts/smoke_wheel.py .local/release-dist/resolvelab-0.8.0-py3-none-any.whl
```

Choose an empty distribution directory. The smoke test creates a disposable virtual
environment outside the checkout and installs the wheel with its pytest extra.
It exercises refund policies, CLI codes, JSON, JUnit, a pytest fixture, a CaseDesk
measurement and offline check, durable recovery and the handoff sample.
CI also replays the complete study in a fresh wheel installation.

For 0.7 and later, check both Linux and Windows isolation jobs, review every
parity mismatch, and verify the external-agent example against the published
version in a separate directory. The `required` job aggregates the checks selected
for each PR. Configure that status in repository rules after it has run successfully.
Ordinary CI and release verification must stay free of hosted model credentials.

## Publication

- Confirm versions in pyproject, package and citation metadata, and the actual release
  date in CHANGELOG and CITATION. Confirm PR checks including historical audits.
- After merge, wait for all main checks on the reviewed commit. Tag it
  `vX.Y.Z` and wait for tag checks on the same commit. The publish workflow
  requires both successful push runs. Run **Verify and publish
  distributions** against that tag. Use `testpypi` for a staging-only rehearsal or
  `pypi` for a single staged release through both indexes.
- The workflow verifies the tag against the project version and main history, checks
  metadata, runs the isolated wheel test, stages on TestPyPI, then compares the downloaded
  wheel and sdist against the build's SHA-256 values. Production requires a successful
  staging check and the configured environment approval. A final job checks PyPI bytes.
- If a staged version exists already, the workflow allows the staging upload to skip it
  but still rejects any byte mismatch. Use a new version if the build changed. Never
  reuse a published version for different bytes. For an incorrect production release,
  assess yanking it and issue a corrected patch release.
- Attach those same verified distributions and the checksum output to the GitHub
  release.

## Verify the public install

After a stable release, follow the [quickstart](quickstart.md#install) in a new
virtual environment outside the checkout. Use the public PyPI index with no extra
index or local wheel directory. Leave the version unpinned to check what users get.

```bash
pip install resolvelab
python -m pip show resolvelab
python -m pip check
resolvelab demo --policy same-key
```

Confirm the version matches the tag, the location is inside the new environment and
the demo passes with one refund of 10. Update the version in
[the consumer example](../examples/github-actions.yml) to the verified PyPI version.
Run `python scripts/check_docs.py --write-badges` and commit the example and changed
badges together. Both READMEs use local SVGs so they work offline. CI checks the
PyPI badge against that pin and the Python badge against `requires-python`.

The package description comes from [docs/pypi.md](pypi.md) at build time.
Edits appear on PyPI with the next release.
