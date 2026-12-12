"""A single budget is shared between Helm-lane commands."""

from unittest.mock import patch

import click
import pytest

from sbkube.commands.deploy import _run_helm_command


def test_deadline_caps_remaining_time_and_existing_helm_limit():
    with patch("sbkube.commands.deploy.time.monotonic", side_effect=[10.0, 15.2]):
        with patch("sbkube.commands.deploy.run_command", return_value=(0, "", "")) as run:
            _run_helm_command(["helm", "a"], 400.0, timeout=300)
            _run_helm_command(["helm", "b"], 20.0, timeout=300)
    assert run.call_args_list[0].kwargs["timeout"] == 300
    assert run.call_args_list[1].kwargs["timeout"] == pytest.approx(4.8)


def test_expired_budget_and_subprocess_timeout_stop_later_commands():
    with patch("sbkube.commands.deploy.time.monotonic", return_value=20.0):
        with patch("sbkube.commands.deploy.run_command") as run:
            with pytest.raises(click.ClickException, match="deadline expired"):
                _run_helm_command(["kubectl", "create"], 20.0)
            run.assert_not_called()
    with patch("sbkube.commands.deploy.time.monotonic", return_value=10.0):
        with patch("sbkube.commands.deploy.run_command", return_value=(-1, "", "Timeout expired")):
            with pytest.raises(click.ClickException, match="outcome may be uncertain"):
                _run_helm_command(["helm", "upgrade"], 20.0, timeout=300)


def test_unbounded_lane_preserves_existing_timeout():
    with patch("sbkube.commands.deploy.run_command", return_value=(0, "", "")) as run:
        _run_helm_command(["helm", "upgrade"], None, timeout=300)
        run.assert_called_once_with(["helm", "upgrade"], timeout=300)


@pytest.mark.parametrize("timeout_on_create", [False, True])
def test_namespace_timeout_removes_cluster_values_file(tmp_path, timeout_on_create):
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from unittest.mock import MagicMock

    from sbkube.commands.deploy import deploy_helm_app
    from sbkube.models.config_model import HelmApp
    from sbkube.utils.output_manager import OutputManager

    chart = tmp_path / "build" / "sample"
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text("name: sample\n")
    created = []

    def capture_tempfile(*args, **kwargs):
        file = NamedTemporaryFile(*args, **kwargs)
        created.append(Path(file.name))
        return file

    responses = [(-1, "", "Timeout expired")]
    if timeout_on_create:
        responses.insert(0, (1, "", "namespace missing"))
    with patch("tempfile.NamedTemporaryFile", side_effect=capture_tempfile):
        with patch("sbkube.commands.deploy.time.monotonic", return_value=1.0):
            with patch("sbkube.commands.deploy.run_command", side_effect=responses) as run:
                with pytest.raises(click.ClickException, match="outcome may be uncertain"):
                    deploy_helm_app(
                        app_name="sample",
                        app=HelmApp(type="helm", chart="repo/sample", namespace="test"),
                        base_dir=tmp_path,
                        charts_dir=tmp_path / "charts",
                        build_dir=tmp_path / "build",
                        app_config_dir=tmp_path,
                        output=MagicMock(spec=OutputManager),
                        cluster_global_values={"global": {"password": "synthetic"}},
                        helm_deadline=10.0,
                    )
    assert run.call_count == (2 if timeout_on_create else 1)
    assert created
    assert all(not path.exists() for path in created)
