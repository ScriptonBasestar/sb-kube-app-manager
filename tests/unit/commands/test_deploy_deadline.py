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
