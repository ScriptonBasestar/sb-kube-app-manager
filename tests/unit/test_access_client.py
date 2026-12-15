"""Route selection preserves TLS and the explicitly chosen kubeconfig."""

import json
import subprocess
from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner

from sbkube.commands.access_client import _selection, resources


def context_for(
    tmp_path: Path, server: str, *, tunnel: bool = False, tls_name: str = ""
):
    cluster_name = "demo-tunnel" if tunnel else "demo"
    config = {
        "clusters": [
            {
                "name": cluster_name,
                "cluster": {
                    "server": server,
                    **({"tls-server-name": tls_name} if tls_name else {}),
                },
            }
        ],
        "contexts": [{"name": "selected", "context": {"cluster": cluster_name}}],
    }
    filename = tmp_path / "config.yaml"
    filename.write_text(yaml.safe_dump(config), encoding="utf-8")
    return click.Context(
        click.Command("sbkube"),
        obj={"kubeconfig": str(filename), "context": "selected"},
    )


def test_direct_rejects_http(tmp_path):
    ctx = context_for(tmp_path, "http://example.test:6443")
    with pytest.raises(click.ClickException, match="HTTPS"):
        _selection(ctx, "demo", "direct")


def test_direct_rejects_tunnel_context(tmp_path):
    ctx = context_for(tmp_path, "https://127.0.0.1:17101", tunnel=True)
    with pytest.raises(click.ClickException, match="targets a tunnel"):
        _selection(ctx, "demo", "direct")


def test_tunnel_preserves_path_and_tls_name(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "sbkube.commands.access_client._route", lambda cluster: {"local_port": 17101}
    )
    ctx = context_for(tmp_path, "https://api.example.test:6443/proxy/cluster")
    args, server = _selection(ctx, "demo", "tunnel")
    assert server == "https://127.0.0.1:17101/proxy/cluster"
    assert args[args.index("--tls-server-name") + 1] == "api.example.test"


def test_tunnel_preserves_explicit_tls_name(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "sbkube.commands.access_client._route", lambda cluster: {"local_port": 17101}
    )
    ctx = context_for(
        tmp_path, "https://127.0.0.1:17101", tunnel=True, tls_name="api.example.test"
    )
    args, _ = _selection(ctx, "demo", "tunnel")
    assert args[args.index("--tls-server-name") + 1] == "api.example.test"


def test_rejects_insecure_tls(tmp_path):
    ctx = context_for(tmp_path, "https://api.example.test:6443")
    filename = Path(ctx.obj["kubeconfig"])
    config = yaml.safe_load(filename.read_text(encoding="utf-8"))
    config["clusters"][0]["cluster"]["insecure-skip-tls-verify"] = True
    filename.write_text(yaml.safe_dump(config), encoding="utf-8")
    with pytest.raises(click.ClickException, match="disables TLS"):
        _selection(ctx, "demo", "direct")


def test_rejects_wrong_cluster(tmp_path):
    ctx = context_for(tmp_path, "https://api.example.test:6443")
    with pytest.raises(click.ClickException, match="not 'other'"):
        _selection(ctx, "other", "direct")


def test_resources_default_preserves_previous_text(monkeypatch):
    commands = []
    monkeypatch.setattr("sbkube.commands.access_client._selection", lambda *a: (["kubectl"], ""))
    monkeypatch.setattr("sbkube.commands.access_client._run", lambda args: (commands.append(args) or subprocess.CompletedProcess(args, 0, "existing table\n", "")))
    result = CliRunner().invoke(resources, ["--cluster", "demo", "--namespace", "data"])
    assert result.exit_code == 0 and result.output == "existing table\n"
    assert commands[0][-1] == "deployment,pod,service,pvc"


def test_resources_json_filters_sensitive_fields(monkeypatch):
    commands = []
    payload = {"kind": "List", "items": [
        {"kind": "Pod", "metadata": {"name": "db-1", "namespace": "data"},
         "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}]},
         "spec": {"containers": [{"env": [{"value": "secret-value"}]}]}},
        {"kind": "Service", "metadata": {"name": "db-rw", "namespace": "data"},
         "spec": {"clusterIP": "10.0.0.1", "ports": [{"port": 5432}, {"port": 53, "protocol": "UDP"}]}}
    ]}
    monkeypatch.setattr("sbkube.commands.access_client._selection", lambda *a: (["kubectl"], ""))
    monkeypatch.setattr("sbkube.commands.access_client._run", lambda args: (commands.append(args) or subprocess.CompletedProcess(args, 0, json.dumps(payload), "")))
    result = CliRunner().invoke(resources, ["--cluster", "demo", "--namespace", "data", "--resource", "pod", "--resource", "service", "--output", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"schema_version": 1, "namespace": "data", "pods": [{"name": "db-1", "ready": True}], "services": [{"name": "db-rw", "tcp_ports": [5432]}]}
    assert commands[0][-3:] == ["pod,service", "-o", "json"]
    assert "secret-value" not in result.output and "10.0.0.1" not in result.output


def test_resources_json_rejects_wrong_namespace_without_leaking_payload(monkeypatch):
    payload = {"kind": "PodList", "items": [{"kind": "Pod", "metadata": {"name": "private", "namespace": "other"}}]}
    monkeypatch.setattr("sbkube.commands.access_client._selection", lambda *a: (["kubectl"], ""))
    monkeypatch.setattr("sbkube.commands.access_client._run", lambda args: subprocess.CompletedProcess(args, 0, json.dumps(payload), ""))
    result = CliRunner().invoke(resources, ["--cluster", "demo", "--namespace", "data", "--resource", "pod", "--output", "json"])
    assert result.exit_code != 0
    assert "Invalid Kubernetes resource observation" in result.output
    assert "private" not in result.output


def test_resources_json_requires_explicit_selection():
    result = CliRunner().invoke(resources, ["--cluster", "demo", "--namespace", "data", "--output", "json"])
    assert result.exit_code != 0
    assert "requires at least one --resource" in result.output


@pytest.mark.parametrize("kind", ["ServiceList", "List"])
def test_resources_json_single_service_accepts_kubectl_list(monkeypatch, kind):
    payload = {"kind": kind, "items": [
        {"kind": "Service", "metadata": {"name": "proxy", "namespace": "infra"},
         "spec": {"ports": [{"port": 5432}, {"port": 53, "protocol": "UDP"}]}}
    ]}
    monkeypatch.setattr("sbkube.commands.access_client._selection", lambda *a: (["kubectl"], ""))
    monkeypatch.setattr("sbkube.commands.access_client._run",
                        lambda args: subprocess.CompletedProcess(args, 0, json.dumps(payload), ""))
    result = CliRunner().invoke(resources, [
        "--cluster", "demo", "--namespace", "infra", "--resource", "service", "--output", "json",
    ])
    assert result.exit_code == 0
    assert json.loads(result.output) == {
        "schema_version": 1, "namespace": "infra", "pods": [],
        "services": [{"name": "proxy", "tcp_ports": [5432]}],
    }
