"""Local-only scoped issuance, RBAC and deployment profile regressions."""

import base64
import json
import stat
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

import click
import pytest
import yaml
from click.testing import CliRunner

from sbkube.cli import main
from sbkube.commands import access_issue, access_tunnel
from sbkube.exceptions import ConfigValidationError
from sbkube.models.unified_config_model import UnifiedSettings
from sbkube.utils.access_profile import AccessProfileError, select_profile

SERVER = "https://127.0.0.1:17101"
TLS = "api.example.test"
SUBJECT = "system:serviceaccount:agents:release-bot"


def token(subject=SUBJECT, lifetime=1800):
    claims = {"sub": subject, "exp": int(time.time()) + lifetime}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"fake.{payload}.fixture"


@pytest.fixture
def scoped(tmp_path, monkeypatch):
    admin, output, config = (
        tmp_path / name for name in ("admin", "deploy", "sbkube.yaml")
    )
    admin.write_text(
        yaml.safe_dump(
            {
                "clusters": [
                    {
                        "name": "demo",
                        "cluster": {
                            "server": "https://api.example.test:6443",
                            "certificate-authority-data": "Q0E=",
                        },
                    }
                ],
                "contexts": [
                    {"name": "demo", "context": {"cluster": "demo", "user": "issuer"}}
                ],
                "users": [{"name": "issuer", "user": {"token": "fixture"}}],
            }
        )
    )
    settings = {
        "kubeconfig": str(admin),
        "kubeconfig_context": "demo",
        "access": {
            "issue_via": "tunnel",
            "namespace": "agents",
            "token_dir": str(tmp_path / "tokens"),
            "deployer": {
                "service_account": "release-bot",
                "kubeconfig": str(output),
                "scope": {"namespace": "production", "deployment": "app"},
            },
        },
    }
    config.write_text(
        yaml.safe_dump(
            {
                "apiVersion": "sbkube/v1",
                "metadata": {"name": "test"},
                "settings": settings,
                "apps": {},
            }
        )
    )
    route = {
        "ssh": "node",
        "remote": "192.0.2.1:6443",
        "via": ["wg", "direct"],
        "local_port": 17101,
    }
    record = {**route, "via": "wg", "port": 17101, "pid": 1234}
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(access_tunnel, "_config", lambda: {"demo": route})
    monkeypatch.setattr(access_tunnel, "_record", lambda path: record)
    monkeypatch.setattr(access_tunnel, "_owned_listener", lambda pid, port: True)
    monkeypatch.setattr(access_issue, "_is_interactive", lambda: True)
    calls = []

    def kubectl(command, **kwargs):
        calls.append(command)
        assert command[0] == "kubectl"
        assert command[command.index("--server") + 1] == SERVER
        assert command[command.index("--tls-server-name") + 1] == TLS
        assert command[command.index("--context") + 1] == "demo"
        if "token" in command:
            assert command[command.index("--kubeconfig") + 1] == str(admin)
            assert command[-5:] == [
                "create",
                "token",
                "release-bot",
                "--duration",
                "1h",
            ]
            return subprocess.CompletedProcess(command, 0, token(), "")
        probe = Path(command[command.index("--kubeconfig") + 1])
        probe_data = yaml.safe_load(probe.read_text())
        assert probe_data["clusters"][0]["cluster"]["server"] == SERVER
        assert Path(probe_data["users"][0]["user"]["tokenFile"]).is_file()
        allowed = command[-4:] in (
            ["get", "deployments.apps/app", "-n", "production"],
            ["patch", "deployments.apps/app", "-n", "production"],
        )
        return subprocess.CompletedProcess(
            command, 0 if allowed else 1, "yes" if allowed else "no", ""
        )

    monkeypatch.setattr(subprocess, "run", kubectl)
    return config, admin, output, settings, record, calls


def invoke(config, *args):
    return CliRunner().invoke(main, ["access", *args, "-f", str(config)])


def test_scoped_issuance_and_profile(scoped):
    config, admin, output, _, _, calls = scoped
    issuer = admin.read_bytes()
    result = invoke(config, "issue")
    assert result.exit_code == 0, result.output
    assert "fixture" not in result.output
    assert admin.read_bytes() == issuer
    generated = yaml.safe_load(output.read_text())
    credential = Path(generated["users"][0]["user"]["tokenFile"])
    assert generated["clusters"][0]["cluster"]["server"] == SERVER
    assert generated["clusters"][0]["cluster"]["tls-server-name"] == TLS
    assert all(
        stat.S_IMODE(path.stat().st_mode) == 0o600 for path in (output, credential)
    )
    assert list(credential.parent.iterdir()) == [credential]
    assert any(command[-3:] == ["*", "*", "-A"] for command in calls)
    profile = select_profile("deploy", {"config_file": str(config)}, {})
    assert profile is not None and profile.tunnel == (SERVER, TLS)
    assert profile.kubeconfig == output
    assert invoke(config, "issue").exit_code == 0


def test_scope_renderer_and_legacy_commands(scoped):
    config, _, _, _, _, calls = scoped
    result = invoke(config, "init", "--print")
    assert result.exit_code == 0, result.output
    sa, role, binding = yaml.safe_load_all(result.output)
    assert [item["kind"] for item in (sa, role, binding)] == [
        "ServiceAccount",
        "Role",
        "RoleBinding",
    ]
    assert sa["metadata"] == {"name": "release-bot", "namespace": "agents"}
    assert sa["automountServiceAccountToken"] is False
    assert (
        role["metadata"]["namespace"]
        == binding["metadata"]["namespace"]
        == "production"
    )
    assert role["rules"] == [
        {
            "apiGroups": ["apps"],
            "verbs": ["get", "patch"],
            "resources": ["deployments"],
            "resourceNames": ["app"],
        }
    ]
    assert binding["roleRef"]["kind"] == "Role"
    assert binding["subjects"] == [{"kind": "ServiceAccount", **sa["metadata"]}]
    assert invoke(config, "init").exit_code != 0
    assert invoke(config, "revoke", "--profile", "all").exit_code != 0
    assert not calls


@pytest.mark.parametrize(
    "change",
    [
        {"readonly_only": True},
        {"auto_profile": False},
        {"issue_via": "direct"},
        {"admin": {"ssh_host": "node", "expected_hostname": "node"}},
        {"deployer": {"service_account": "sbkube-deployer"}},
        {"deployer": {"token_ttl": "1h1s"}},
        {"deployer": {"scope": {"deployment": "*"}}},
    ],
)
def test_invalid_scoped_settings(scoped, change):
    settings = scoped[3]
    access = settings["access"]
    for key, value in change.items():
        if key == "deployer":
            access[key].update(value)
        else:
            access[key] = value
    with pytest.raises(ConfigValidationError):
        UnifiedSettings(**settings)


@pytest.mark.parametrize("args", [("--ttl", "2h"), ("--via", "direct")])
def test_refuses_override_before_mint(scoped, args):
    config, _, output, _, _, calls = scoped
    assert invoke(config, "issue", *args).exit_code != 0
    assert not output.exists() and not calls


def test_refuses_unmanaged_or_non_wg(scoped, monkeypatch):
    config, _, output, _, record, calls = scoped
    record["via"] = "direct"
    assert invoke(config, "issue").exit_code != 0
    record["via"] = "wg"
    monkeypatch.setattr(access_tunnel, "_owned_listener", lambda pid, port: False)
    assert invoke(config, "issue").exit_code != 0
    monkeypatch.setattr(access_tunnel, "_record", lambda path: None)
    assert invoke(config, "issue").exit_code != 0
    assert not output.exists() and not calls


def test_refuses_broad_grant_without_publishing(scoped, monkeypatch):
    config, _, output, _, _, _ = scoped
    assert invoke(config, "issue").exit_code == 0
    saved = output.read_bytes()
    credential = Path(yaml.safe_load(saved)["users"][0]["user"]["tokenFile"])
    original = credential.read_bytes()
    fake = Mock(return_value=subprocess.CompletedProcess([], 0, "yes", ""))
    real_run = subprocess.run

    def broad(command, **kwargs):
        return (
            real_run(command, **kwargs)
            if "token" in command
            else fake(command, **kwargs)
        )

    monkeypatch.setattr(subprocess, "run", broad)
    assert invoke(config, "issue").exit_code != 0
    assert output.read_bytes() == saved and credential.read_bytes() == original
    assert list(credential.parent.iterdir()) == [credential]


def test_subject_ttl_and_route_change_fail_closed(scoped, monkeypatch):
    config, _, output, _, record, calls = scoped
    for bad in (token("other"), token(lifetime=7200)):
        with monkeypatch.context() as patch:
            patch.setattr(access_issue, "mint_token", lambda *a, value=bad, **kw: value)
            assert invoke(config, "issue").exit_code != 0
        assert not output.exists() and not calls
    assert invoke(config, "issue").exit_code == 0
    record["via"] = "direct"
    with pytest.raises(click.ClickException, match="WireGuard"):
        select_profile("deploy", {"config_file": str(config)}, {})
    record["via"] = "wg"
    data = yaml.safe_load(output.read_text())
    data["clusters"][0]["cluster"]["server"] = "https://127.0.0.1:1234"
    output.write_text(yaml.safe_dump(data))
    with pytest.raises(AccessProfileError, match="registered tunnel"):
        select_profile("deploy", {"config_file": str(config)}, {})


def test_human_only_and_schema(scoped, monkeypatch):
    config, _, _, _, _, calls = scoped
    monkeypatch.setattr(access_issue, "_is_interactive", lambda: False)
    assert invoke(config, "issue").exit_code != 0
    assert not calls
    assert "DeploymentScope" in UnifiedSettings.model_json_schema()["$defs"]


@pytest.mark.parametrize("extra", [{"exec": {"command": "fixture"}}, {"as": "other"}])
def test_reject_dynamic_or_impersonated_issuer(scoped, extra):
    config, admin, output, _, _, calls = scoped
    source = yaml.safe_load(admin.read_text())
    source["users"][0]["user"].update(extra)
    admin.write_text(yaml.safe_dump(source))
    result = invoke(config, "issue")
    assert result.exit_code != 0 and "static issuer" in result.output
    assert not calls and not output.exists()
