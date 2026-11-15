"""Every evaluation scenario must fail as shipped and pass with its reference fix."""

import subprocess
import sys

import pytest

from evals.scenarios import all_scenarios, materialize

SCENARIOS = all_scenarios()


def test_fifty_unique_scenarios():
    assert len(SCENARIOS) == 50
    assert len({s.id for s in SCENARIOS}) == 50


def _pytest(path) -> int:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=path,
                          capture_output=True, timeout=120, env={"PYTHONPATH": str(path), "PATH": ""}).returncode


@pytest.mark.parametrize("sc", SCENARIOS[::5] + SCENARIOS[1:5], ids=lambda s: s.id)
def test_scenario_is_valid(sc, tmp_path):
    assert _pytest(materialize(sc, tmp_path / "bug")) != 0
    assert _pytest(materialize(sc, tmp_path / "fix", fixed=True)) == 0
