"""`deploy --via tunnel` through the real CLI.

Only PATH lookup and child processes are faked; profile selection, the tunnel
registry and routing are real.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner, Result

from sbkube.cli import main
from sbkube.exceptions import KubernetesConnectionError
from tests.unit.utils.test_access_profile import _profiles

_PINNED_ROUTE = {
    "kubectl": ["--server", "https://127.0.0.1:18443", "--tls-server-name", "home"],
    "helm": [
        "--kube-apiserver",
        "https://127.0.0.1:18443",
        "--kube-tls-server-name",
        "home",
    ],
}


def _api_step(argv: list[str]) -> str | None:
    """Name a client call that reaches the API server; None for local-only calls."""
    if argv[0] not in _PINNED_ROUTE or argv[1] in {"version", "config"}:
        return None
    return " ".join(argv[:2])


def _deploy_via_tunnel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    tunnel_drops_at: str | None = None,
) -> tuple[Result, list[list[str]], Path]:
    """Deploy a Helm app then a YAML app; the tunnel stays down once it drops."""
    root = tmp_path / "root"
    (root / "chart").mkdir(parents=True)
    config, _, deployer = _profiles(root)
    with config.open("a") as stream:
        stream.write(
            "apps:\n"
            "  web: {type: helm, chart: ./chart, namespace: demo}\n"
            "  cm: {type: yaml, manifests: [cm.yaml], namespace: demo,"
            " depends_on: [web]}\n"
        )
    (root / "chart" / "Chart.yaml").write_text(
        "apiVersion: v2\nname: web\nversion: 0.1.0\n"
    )
    (root / "cm.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: cm}\n"
    )
    registry = tmp_path / "tunnels.json"
    registry.write_text(
        json.dumps(
            {
                "clusters": {
                    "home": {
                        "ssh": "cluster-host",
                        "remote": "192.0.2.1:6443",
                        "via": ["direct"],
                        "local_port": 18443,
                    }
                }
            }
        )
    )
    for name in tuple(os.environ):
        if name.startswith("HELM_KUBE"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("SBKUBE_TUNNEL_PORT", raising=False)
    monkeypatch.delenv("SBKUBE_OUTPUT_FORMAT", raising=False)
    monkeypatch.setenv("SBKUBE_TUNNEL_CONFIG", str(registry))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(root)

    calls: list[list[str]] = []
    dropped = False

    def run(
        argv: list[str], *args: Any, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        nonlocal dropped
        calls.append(list(argv))
        if argv[0] == "git":
            return subprocess.CompletedProcess(argv, 128, "", "not a repository")
        step = _api_step(argv)
        dropped = dropped or (step is not None and step == tunnel_drops_at)
        if dropped and step is not None:
            error = "dial tcp 127.0.0.1:18443: connect: connection refused"
            return subprocess.CompletedProcess(argv, 1, "", error)
        stdout = "REVISION: 1\n" if step == "helm upgrade" else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", run)

    result = CliRunner().invoke(main, ["deploy", "--via", "tunnel", "-f", str(config)])
    return result, calls, deployer


def _pinned_steps(calls: list[list[str]], deployer: Path) -> list[str]:
    """Return the API steps after checking each used the same route and identity."""
    steps = []
    for argv in calls:
        step = _api_step(argv)
        if step is None:
            continue
        route = _PINNED_ROUTE[argv[0]]
        assert argv[-4:] == route, argv
        assert argv.count(route[0]) == 1, argv
        assert argv[argv.index("--kubeconfig") + 1] == str(deployer), argv
        steps.append(step)
    return steps


def test_deploy_tunnel_cli_probe_and_applies_share_pinned_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, deployer = _deploy_via_tunnel(tmp_path, monkeypatch)

    assert result.exit_code == 0, result.output
    assert _pinned_steps(calls, deployer) == [
        "kubectl cluster-info",
        "kubectl get",
        "helm upgrade",
        "kubectl apply",
    ]
    assert "App group 'root' deployed: 2/2 apps" in result.output


def test_deploy_tunnel_cli_failed_probe_applies_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, deployer = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at="kubectl cluster-info"
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, KubernetesConnectionError), result.output
    assert _pinned_steps(calls, deployer) == ["kubectl cluster-info"]
    assert "App group" not in result.output


@pytest.mark.parametrize(
    ("drop_at", "steps", "deployed"),
    [
        # A lost Helm connection stops the group before the YAML app.
        ("helm upgrade", ["kubectl cluster-info", "kubectl get", "helm upgrade"], 0),
        (
            "kubectl apply",
            ["kubectl cluster-info", "kubectl get", "helm upgrade", "kubectl apply"],
            1,
        ),
    ],
)
def test_deploy_tunnel_cli_drop_during_apply_fails_without_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drop_at: str,
    steps: list[str],
    deployed: int,
) -> None:
    result, calls, deployer = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at=drop_at
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit), result.output
    # One attempt per step: no retry and no other route.
    assert _pinned_steps(calls, deployer) == steps
    assert f"❌ App group 'root' deployed: {deployed}/2 apps" in result.output
    assert "✅ App group" not in result.output
    assert "YAML app deployed" not in result.output
