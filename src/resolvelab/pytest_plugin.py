"""Opt in from conftest.py with pytest_plugins = ["resolvelab.pytest_plugin"]."""

import pytest

from .testing import assert_scenario


@pytest.fixture
def resolvelab_case():
    """Call resolvelab_case(path, agent) to check a disposable scenario."""
    return assert_scenario
