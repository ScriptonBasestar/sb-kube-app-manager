"""Deadline propagation is scoped to one deploy invocation."""

import subprocess
from unittest.mock import patch

import pytest

from sbkube.utils.deploy_deadline import (
    DeployDeadlineExceeded,
    budgeted_run,
    check_deploy_deadline,
    deploy_deadline_scope,
)


def test_context_reset_on_success_and_error():
    @deploy_deadline_scope
    def invoke(*, deadline, fail=False):
        check_deploy_deadline()
        if fail:
            raise ValueError("failure")
        return deadline

    with patch("sbkube.utils.deploy_deadline.time.monotonic", return_value=10.0):
        assert invoke(deadline=2) == 2
        with pytest.raises(ValueError):
            invoke(deadline=2, fail=True)
    # Unscoped calls do not inherit the earlier deadline.
    with patch("sbkube.utils.deploy_deadline.time.monotonic", return_value=100.0):
        check_deploy_deadline()


def test_shared_budget_caps_child_and_preserves_existing_shorter_timeout():
    @deploy_deadline_scope
    def invoke(*, deadline):
        budgeted_run(["first"], timeout=2)
        budgeted_run(["second"], timeout=20)

    with patch("sbkube.utils.deploy_deadline.time.monotonic", return_value=10.0):
        with patch("sbkube.utils.deploy_deadline.subprocess.run") as run:
            invoke(deadline=5)
    assert run.call_args_list[0].kwargs["timeout"] == 2
    assert run.call_args_list[1].kwargs["timeout"] == 5


def test_expiry_prevents_child_start_and_reports_uncertain_timeout():
    @deploy_deadline_scope
    def invoke(*, deadline):
        budgeted_run(["write"])

    with patch("sbkube.utils.deploy_deadline.time.monotonic", side_effect=[1, 1, 3]):
        with patch("sbkube.utils.deploy_deadline.subprocess.run") as run:
            with pytest.raises(DeployDeadlineExceeded):
                invoke(deadline=1)
            run.assert_not_called()
    with patch("sbkube.utils.deploy_deadline.time.monotonic", return_value=1):
        with patch("sbkube.utils.deploy_deadline.subprocess.run", side_effect=subprocess.TimeoutExpired("write", 2)):
            with pytest.raises(DeployDeadlineExceeded, match="outcome may be uncertain"):
                invoke(deadline=2)


@pytest.mark.parametrize("kind", ["yaml", "action"])
def test_deadline_removes_generated_yaml(tmp_path, kind):
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from unittest.mock import MagicMock

    from sbkube.commands.deploy import deploy_action_app, deploy_yaml_app
    from sbkube.models.config_model import ActionApp, ActionSpec, YamlApp
    from sbkube.utils.output_manager import OutputManager

    (tmp_path / "app.yaml").write_text("apiVersion: v1\nkind: ConfigMap\n")
    created = []

    def capture_tempfile(*args, **kwargs):
        file = NamedTemporaryFile(*args, **kwargs)
        created.append(Path(file.name))
        return file

    if kind == "yaml":
        app = YamlApp(manifests=["app.yaml"])
        deploy = deploy_yaml_app
    else:
        app = ActionApp(actions=[ActionSpec(type="apply", path="app.yaml")])
        deploy = deploy_action_app
    with patch("tempfile.NamedTemporaryFile", side_effect=capture_tempfile):
        with patch("sbkube.commands.deploy.run_command", side_effect=DeployDeadlineExceeded):
            with pytest.raises(DeployDeadlineExceeded):
                deploy(
                    app_name="sample",
                    app=app,
                    base_dir=tmp_path,
                    app_config_dir=tmp_path,
                    output=MagicMock(spec=OutputManager),
                )
    assert created
    assert all(not path.exists() for path in created)


def test_cli_preflight_and_deploy_share_one_parsed_deadline(monkeypatch):
    import click
    from click.testing import CliRunner

    from sbkube.utils import deploy_gate

    now = [10.0]
    monkeypatch.setattr("sbkube.utils.deploy_deadline.time.monotonic", lambda: now[0])
    calls = []

    def subprocess_run(*args, **kwargs):
        calls.append(kwargs["timeout"])
        now[0] += 2.0
        return subprocess.CompletedProcess(args[0], 0)

    def gate(_name, _kwargs, _reason):
        budgeted_run(["gate"], timeout=60)

    monkeypatch.setattr("sbkube.utils.deploy_deadline.subprocess.run", subprocess_run)
    monkeypatch.setattr(deploy_gate, "run_gate", gate)

    @click.command(name="deploy")
    @click.option("--deadline", type=click.IntRange(min=1), default=None)
    @deploy_deadline_scope
    def command(deadline):
        budgeted_run(["body"], timeout=60)

    deploy_gate.install_gate(command)
    result = CliRunner().invoke(command, ["--deadline", "5"])
    assert result.exit_code == 0, result.output
    assert calls == [5.0, 3.0]
    now[0] = 20.0
    check_deploy_deadline()


def test_preflight_deadline_failure_stops_callback_and_restores_scope(monkeypatch):
    import click
    from click.testing import CliRunner

    from sbkube.utils import deploy_gate

    called = []
    monkeypatch.setattr("sbkube.utils.deploy_deadline.time.monotonic", lambda: 10.0)
    monkeypatch.setattr(
        "sbkube.utils.deploy_deadline.subprocess.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("gate", 1)),
    )
    monkeypatch.setattr(
        deploy_gate, "run_gate", lambda *_args: budgeted_run(["gate"], timeout=60)
    )

    @click.command(name="deploy")
    @click.option("--deadline", type=click.IntRange(min=1), default=None)
    def command(deadline):
        called.append(deadline)

    deploy_gate.install_gate(command)
    result = CliRunner().invoke(command, ["--deadline", "1"])
    assert result.exit_code != 0
    assert "outcome may be uncertain" in result.output
    assert not called
    monkeypatch.setattr("sbkube.utils.deploy_deadline.time.monotonic", lambda: 100.0)
    check_deploy_deadline()


def test_other_gated_commands_do_not_acquire_deploy_deadline(monkeypatch):
    from sbkube.utils import deploy_gate

    monkeypatch.setattr(
        "sbkube.utils.deploy_deadline.time.monotonic",
        lambda: (_ for _ in ()).throw(AssertionError("unexpected deadline")),
    )
    monkeypatch.setattr(deploy_gate, "run_gate", lambda *_args: None)
    called = []
    deploy_gate.gate_callback("apply", lambda **kwargs: called.append(kwargs))(target="local")
    assert called == [{"target": "local"}]
