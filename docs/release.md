# Release a verified distribution

The [release workflow](../.github/workflows/release.yml) is manual. Its default target
`verify` builds and checks artifacts without publishing. Branch pushes and ordinary CI
never publish. A release run builds the wheel from the source distribution once, then
uses those files throughout that run.

## One-time setup

1. Configure protected GitHub environments named `testpypi` and `pypi`. Limit deployment
   to reviewed release tags and configure approval for the production environment.
2. Configure a trusted publisher **on each index** for project `resolvelab`, owner
   `Ta0p1`, repository `ResolveLab`, workflow filename `release.yml`, and that index's
   environment. For the first upload use a pending publisher if the name is available.
   See the [PyPA guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/).
3. Only publishing jobs receive OIDC permission. They download the checked artifact
   without checking out or executing project code. No permanent upload token is needed.

## Preflight

From a clean checkout on Python 3.11+ run

```bash
python -m pip install -c constraints.txt -e ".[dev]" twine
python -m pytest -q
python scripts/check_proxy_parity.py
python -m build --outdir .local/release-dist
python -m twine check --strict .local/release-dist/*
python scripts/check_distribution.py .local/release-dist --tag v0.6.0
python scripts/smoke_wheel.py .local/release-dist/resolvelab-0.6.0-py3-none-any.whl
```

Choose an empty distribution directory. The smoke test creates a disposable virtual
environment outside the checkout and installs the wheel with its pytest extra.
It exercises refund policies, CLI codes, JSON, JUnit, a pytest fixture, a CaseDesk
measurement and offline check, and durable recovery.

## Publication

- Confirm versions in pyproject, package and citation metadata, and the actual release
  date in CHANGELOG and CITATION. Confirm PR checks including historical audits.
- After merge, tag the reviewed main commit `vX.Y.Z`. Run **Verify and publish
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
  release. Confirm the public installation from a new environment.
