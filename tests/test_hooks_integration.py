"""Exercise hooks through the unified CLI without deploying to a real cluster."""

import pytest
import yaml
from click.testing import CliRunner

from sbkube.cli import main as cli
from sbkube.commands import deploy, prepare


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Keep the real parser, hook executor and stage sequencing."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(prepare, "check_helm_installed_or_exit", lambda: None)
    monkeypatch.setattr(deploy, "check_kubectl_installed_or_exit", lambda: None)
    monkeypatch.setattr(deploy, "check_cluster_connectivity_or_exit", lambda **_: None)
    monkeypatch.setattr(
        "sbkube.utils.cli_check.validate_context_exists", lambda *_a, **_kw: (True, [], None)
    )
    monkeypatch.setattr(deploy, "deploy_yaml_app", lambda *_a, **_kw: True)
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.touch()
    (tmp_path / "app.yaml").write_text("apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: demo\n")
    return {
        "apiVersion": "sbkube/v1",
        "metadata": {"name": "demo"},
        "settings": {"namespace": "demo", "kubeconfig": str(kubeconfig), "kubeconfig_context": "test"},
        "hooks": {
            stage: {"pre": [f"echo before-{stage}"], "post": [f"echo after-{stage}"]}
            for stage in ("prepare", "template", "deploy")
        },
        "apps": {
            "demo": {
                "type": "yaml",
                "manifests": ["app.yaml"],
                "hooks": {
                    "pre_prepare": ["echo app-prepare"],
                    "pre_deploy": ["echo app-deploy"],
                    "on_deploy_failure": ["echo deploy-failed"],
                },
            }
        },
    }


def invoke(project, stage, *options):
    with open("sbkube.yaml", "w", encoding="utf-8") as stream:
        yaml.safe_dump(project, stream)
    return CliRunner().invoke(cli, [stage, "-f", "sbkube.yaml", *options])


@pytest.mark.parametrize("stage", ["prepare", "template", "deploy", "apply"])
def test_hooks_dry_run(project, stage) -> None:
    options = ["--skip-prepare", "--skip-build"] if stage == "apply" else []
    result = invoke(project, stage, "--dry-run", *options)
    assert result.exit_code == 0, result.output
    assert "dry-run" in result.output.lower()
    actual = "deploy" if stage == "apply" else stage
    assert f"before-{actual}" in result.output
    assert f"after-{actual}" in result.output
    if actual in ("prepare", "deploy"):
        assert f"app-{actual}" in result.output


def test_hooks_with_failing_script(project) -> None:
    project["hooks"]["prepare"]["pre"] = ["false"]
    result = invoke(project, "prepare", "--skip-preflight")
    assert result.exit_code != 0
    assert "Pre-prepare hook failed" in result.output


def test_hooks_environment_variables(project, monkeypatch) -> None:
    from sbkube.utils.hook_executor import HookExecutor

    observed = []
    original = HookExecutor._execute_single_command

    def observe(self, command, hook_type, env=None):
        if hook_type == "pre_deploy":
            observed.append((env["SBKUBE_APP_NAME"], env["SBKUBE_RELEASE_NAME"]))
        return original(self, command, hook_type, env)

    monkeypatch.setattr(HookExecutor, "_execute_single_command", observe)
    result = invoke(project, "deploy", "--dry-run")
    assert result.exit_code == 0, result.output
    assert observed == [("demo", "demo")]


def test_hooks_without_config(project) -> None:
    del project["hooks"]
    del project["apps"]["demo"]["hooks"]
    result = invoke(project, "prepare", "--dry-run", "--skip-preflight")
    assert result.exit_code == 0, result.output
    assert "Would execute hook" not in result.output


def test_app_hook_on_failure(project, monkeypatch) -> None:
    monkeypatch.setattr(deploy, "deploy_yaml_app", lambda *_a, **_kw: False)
    result = invoke(project, "deploy", "--dry-run")
    assert result.exit_code != 0
    assert "deploy-failed" in result.output
