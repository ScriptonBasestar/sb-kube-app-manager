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
