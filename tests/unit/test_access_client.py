"""Route selection preserves TLS and the explicitly chosen kubeconfig."""

from pathlib import Path

import click
import pytest
import yaml

from sbkube.commands.access_client import _selection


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
