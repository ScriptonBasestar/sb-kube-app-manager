"""통합 설정 최상위 `hooks.prepare`·`hooks.build`·`hooks.template` 실행 테스트."""

from types import SimpleNamespace

import pytest
import yaml
from click.testing import CliRunner

from sbkube.commands import build, prepare, template
from sbkube.utils.hook_executor import HookExecutor

STAGES = {
    "prepare": (prepare, "prepare_http_app"),
    "build": (build, "build_http_app"),
    "template": (template, "template_http_app"),
}


@pytest.fixture(params=STAGES)
def stage(request, tmp_path, monkeypatch):
    """HTTP 앱 하나와 명령 수준 훅을 가진 통합 설정으로 한 단계를 실행한다."""
    name = request.param
    module, helper_name = STAGES[name]
    hooks = {"pre": ["before"], "post": ["after"], "on_failure": ["failed"]}
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.touch()
    config_file = tmp_path / "sbkube.yaml"
    config_file.write_text(
        yaml.safe_dump(
            {
                "apiVersion": "sbkube/v1",
                "settings": {
                    "kubeconfig": str(kubeconfig),
                    "kubeconfig_context": "test",
                    "namespace": "demo",
                },
                "apps": {
                    "first": {
                        "type": "http",
                        "url": "https://example.com/first.yaml",
                        "dest": "first.yaml",
                    }
                },
                "hooks": {name: hooks},
            }
        ),
        encoding="utf-8",
    )
    run = SimpleNamespace(name=name, events=[], failing_phase=None, outcome=True)

    def run_hook(_self, hook_config, hook_phase, command_name=""):
        assert {key: hook_config[key] for key in hooks} == hooks
        assert command_name == name
        run.events.append(hook_phase)
        return hook_phase != run.failing_phase

    def run_helper(*_args, **_kwargs):
        run.events.append("helper")
        if isinstance(run.outcome, Exception):
            raise run.outcome
        return run.outcome

    monkeypatch.setattr(HookExecutor, "execute_command_hooks", run_hook)
    monkeypatch.setattr(module, helper_name, run_helper)
    monkeypatch.setattr(prepare, "check_helm_installed_or_exit", lambda: None)
    monkeypatch.setattr(
        "sbkube.utils.cli_check.validate_context_exists",
        lambda *_args, **_kwargs: (True, [], None),
    )
    run.invoke = lambda: CliRunner().invoke(
        module.cmd, ["-f", str(config_file)], obj={"format": "human"}
    )
    return run


@pytest.mark.parametrize(
    ("failing_phase", "outcome", "expected"),
    [
        (None, True, ["pre", "helper", "post"]),
        (None, False, ["pre", "helper", "on_failure"]),
        ("pre", True, ["pre"]),
    ],
)
def test_unified_config_runs_stage_hooks(stage, failing_phase, outcome, expected):
    stage.failing_phase = failing_phase
    stage.outcome = outcome

    result = stage.invoke()

    assert stage.events == expected, result.output
    succeeded = failing_phase is None and outcome
    assert (result.exit_code == 0) is succeeded, result.output


@pytest.mark.parametrize("stage", ["template"], indirect=True)
def test_template_exception_runs_failure_hook_once(stage):
    stage.outcome = RuntimeError("render failed")

    result = stage.invoke()

    assert stage.events == ["pre", "helper", "on_failure"], result.output
    assert result.exit_code != 0


@pytest.mark.parametrize("stage", ["template"], indirect=True)
def test_template_post_hook_failure_runs_failure_hook(stage):
    stage.failing_phase = "post"

    result = stage.invoke()

    assert stage.events == ["pre", "helper", "post", "on_failure"], result.output
    assert result.exit_code != 0
