"""Agent history output through the actual CLI in an isolated HOME."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sbkube.models.deployment_state import Deployment
from sbkube.state.database import DeploymentDatabase

ROOT = Path(__file__).resolve().parents[2]
CASES = [
    (["success"], 5, (1, 0, 0, 0, 0), "done"),
    ([], 5, (0, 0, 0, 0, 0), "done"),
    (["success"] * 8 + ["failed"] * 2, 10, (8, 2, 0, 0, 0), "inspect_failed"),
    (["success"] * 8 + ["pending"] * 2, 10, (8, 0, 0, 2, 0), "lookup"),
    (["success", "failed", "pending"], 5, (1, 1, 0, 1, 0), "lookup"),
    (["success"] * 5 + ["failed"], 5, (5, 1, 0, 0, 1), "inspect_failed"),
    (["rolled_back"], 5, (0, 0, 1, 0, 0), "done"),
    (["rolled_back", "failed"], 5, (0, 1, 1, 0, 0), "inspect_failed"),
    (["rolled_back", "failed", "pending"], 5, (0, 1, 1, 1, 0), "lookup"),
]


def invoke(home, *args):
    env = {**os.environ, "HOME": str(home), "PYTHONPATH": str(ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "sbkube.cli", *args],
        cwd=home,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(("statuses", "limit", "expected", "next_action"), CASES)
def test_history_agent_cases(tmp_path, statuses, limit, expected, next_action):
    db = DeploymentDatabase(tmp_path / ".sbkube" / "deployments.db")
    with db.get_session() as session:
        for index, status in enumerate(statuses):
            session.add(
                Deployment(
                    deployment_id=f"dep-{index:03}",
                    timestamp=datetime(2025, 1, 1) - timedelta(minutes=index),
                    cluster="test",
                    namespace="test",
                    app_config_dir="fixtures",
                    config_file_path="fixtures/config.yaml",
                    command="deploy",
                    status=status,
                    config_snapshot={},
                    error_message="SECRET-MUST-NOT-APPEAR",
                )
            )
        session.commit()
    result = invoke(
        tmp_path,
        "--format",
        "json",
        "history",
        "--agent-summary",
        "--limit",
        str(limit),
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert (
        tuple(
            data["summary"][key]
            for key in ("ok", "failed", "rolled_back", "unknown", "omitted")
        )
        == expected
    )
    assert data["next"] == next_action
    if data["summary"]["omitted"]:
        assert data["more"] is not None
        assert f"--limit {len(statuses)}" in data["more"]
    assert "SECRET-MUST-NOT-APPEAR" not in result.stdout + result.stderr
    text_result = invoke(
        tmp_path, "--format", "llm", "history", "--agent-summary", "--limit", str(limit)
    )
    assert text_result.returncode == 0, text_result.stderr
    assert f"next={next_action}" in text_result.stdout.splitlines()[0]
    assert f"rolled_back={expected[2]}" in text_result.stdout.splitlines()[0]
    assert "SECRET-MUST-NOT-APPEAR" not in text_result.stdout + text_result.stderr


def test_help_and_rejected_input_are_noninteractive(tmp_path):
    help_result = invoke(tmp_path, "history", "--help")
    assert help_result.returncode == 0
    assert "--agent-summary" in help_result.stdout
    result = invoke(
        tmp_path, "--format", "json", "history", "--agent-summary", "--limit", "0"
    )
    assert result.returncode == 2
    assert not (tmp_path / ".sbkube").exists()


def test_explicit_json_overrides_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SBKUBE_OUTPUT_FORMAT", "llm")
    result = invoke(tmp_path, "--format", "json", "history", "--agent-summary")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["summary"]["total"] == 0


def test_database_failure_does_not_leak_raw_error(tmp_path):
    (tmp_path / ".sbkube").write_text("not a directory")
    result = invoke(tmp_path, "--format", "json", "history", "--agent-summary")
    assert result.returncode == 1
    assert not result.stdout
    assert "History summary unavailable" in result.stderr
    assert str(tmp_path) not in result.stderr


def test_limit_hint_preserves_selected_filter(tmp_path):
    db = DeploymentDatabase(tmp_path / ".sbkube" / "deployments.db")
    with db.get_session() as session:
        for index, cluster in enumerate(("chosen", "chosen", "other")):
            session.add(
                Deployment(
                    deployment_id=f"dep-{index}",
                    timestamp=datetime(2025, 1, 1) - timedelta(minutes=index),
                    cluster=cluster,
                    namespace="test",
                    app_config_dir="fixtures",
                    config_file_path="fixtures/config.yaml",
                    command="deploy",
                    status="failed",
                    config_snapshot={},
                )
            )
        session.commit()
    output = invoke(
        tmp_path,
        "--format",
        "json",
        "history",
        "--agent-summary",
        "--cluster",
        "chosen",
        "--limit",
        "1",
    )
    assert output.returncode == 0, output.stderr
    result = json.loads(output.stdout)
    assert result["summary"]["total"] == 2
    assert result["summary"]["omitted"] == 1
    assert "reuse the current filters" in result["more"]
    second = invoke(
        tmp_path,
        "--format",
        "json",
        "history",
        "--agent-summary",
        "--cluster",
        "chosen",
        "--limit",
        "2",
    )
    assert second.returncode == 0, second.stderr
    assert {row["id"] for row in json.loads(second.stdout)["rows"]} == {
        "dep-0",
        "dep-1",
    }
