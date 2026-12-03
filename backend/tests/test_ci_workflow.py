"""Verify that CI propagates test failures and runs both suites."""

import os
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[2]


def test_backend_step_fails_on_pytest_collection_error(tmp_path):
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yaml").read_text())
    steps = workflow["jobs"]["test-backend"]["steps"]
    command = next(step["run"] for step in steps if step.get("name") == "Run backend tests")
    python = tmp_path / "python"
    python.write_text('#!/bin/sh\n[ "$1 $2" = "-m pytest" ] || exit 99\nexit 2\n')
    python.chmod(0o755)

    result = subprocess.run(
        ["bash", "-e", "-c", command],
        cwd=ROOT,
        env={**os.environ, "PATH": f'{tmp_path}:{os.environ["PATH"]}'},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2, result.stdout + result.stderr


def test_ci_installs_the_oracle_and_runs_the_node_suite():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yaml").read_text())
    steps = workflow["jobs"]["test-backend"]["steps"]
    commands = {step["name"]: step["run"] for step in steps if "run" in step}
    assert "policyengine-uk" in commands["Install dependencies"]
    assert "node --test" in commands["Run Node tests"]
    assert "tests/test_student_loan_detail.js" in commands["Run Node tests"]
