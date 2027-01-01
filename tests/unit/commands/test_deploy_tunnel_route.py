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

_HELM_FIRST_APPS = (
    "apps:\n"
    "  web: {type: helm, chart: ./chart, namespace: demo}\n"
    "  cm: {type: yaml, manifests: [cm.yaml], namespace: demo, depends_on: [web]}\n"
)
_YAML_FIRST_APPS = (
    "apps:\n"
    "  cm: {type: yaml, manifests: [cm.yaml], namespace: demo}\n"
    "  web: {type: helm, chart: ./chart, namespace: demo, depends_on: [cm]}\n"
)
# Only the first matches a recognised connection error.
_REFUSED = "dial tcp 127.0.0.1:18443: connect: connection refused"
_EOF = "error: unexpected EOF"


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
    error: str = _REFUSED,
    apps: str = _HELM_FIRST_APPS,
    tunnel: bool = True,
) -> tuple[Result, list[list[str]], Path]:
    """Deploy a Helm and a YAML app; the connection stays down once it drops."""
    root = tmp_path / "root"
    (root / "chart").mkdir(parents=True)
    config, _, deployer = _profiles(root)
    with config.open("a") as stream:
        stream.write(apps)
    with deployer.open("a") as stream:
        stream.write("current-context: home\n")  # shell hooks require it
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
            return subprocess.CompletedProcess(argv, 1, "", error)
        stdout = "REVISION: 1\n" if step == "helm upgrade" else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", run)

    via = ["--via", "tunnel"] if tunnel else []
    result = CliRunner().invoke(main, ["deploy", *via, "-f", str(config)])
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
        context_flag = "--kube-context" if argv[0] == "helm" else "--context"
        assert argv.count(context_flag) == 1, argv
        assert argv[argv.index(context_flag) + 1] == "home", argv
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


@pytest.mark.parametrize("error", [_REFUSED, _EOF], ids=["refused", "eof"])
def test_deploy_tunnel_cli_failed_probe_applies_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    result, calls, deployer = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at="kubectl cluster-info", error=error
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, KubernetesConnectionError), result.output
    assert _pinned_steps(calls, deployer) == ["kubectl cluster-info"]
    assert "App group" not in result.output


# A failed namespace lookup reads as "missing", so creation is attempted. A
# recognised connection error from an apply stops the group; EOF does not.
_LOOKUP_LOST = ["kubectl get", "kubectl create", "kubectl apply"]
_HELM_LOST = ["kubectl get", "helm upgrade"]
_ALL_APPLIES = ["kubectl get", "helm upgrade", "kubectl apply"]


@pytest.mark.parametrize(
    ("drop_at", "error", "steps", "deployed"),
    [
        pytest.param("kubectl get", _REFUSED, _LOOKUP_LOST, 0, id="lookup-refused"),
        pytest.param("kubectl get", _EOF, _LOOKUP_LOST, 0, id="lookup-eof"),
        pytest.param("helm upgrade", _REFUSED, _HELM_LOST, 0, id="helm-refused"),
        pytest.param("helm upgrade", _EOF, _ALL_APPLIES, 0, id="helm-eof"),
        pytest.param("kubectl apply", _REFUSED, _ALL_APPLIES, 1, id="yaml-refused"),
        pytest.param("kubectl apply", _EOF, _ALL_APPLIES, 1, id="yaml-eof"),
    ],
)
def test_deploy_tunnel_cli_drop_after_probe_fails_without_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drop_at: str,
    error: str,
    steps: list[str],
    deployed: int,
) -> None:
    result, calls, deployer = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at=drop_at, error=error
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit), result.output
    # One attempt per step: no retry and no other route.
    assert _pinned_steps(calls, deployer) == ["kubectl cluster-info", *steps]
    assert f"❌ App group 'root' deployed: {deployed}/2 apps" in result.output
    assert "✅ App group" not in result.output
    assert "YAML app deployed" not in result.output


def test_deploy_tunnel_cli_lost_yaml_connection_stops_later_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, deployer = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at="kubectl apply", apps=_YAML_FIRST_APPS
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit), result.output
    # The Helm app behind the YAML app makes no lookup and no upgrade.
    assert _pinned_steps(calls, deployer) == ["kubectl cluster-info", "kubectl apply"]
    assert "❌ App group 'root' deployed: 0/2 apps" in result.output


@pytest.mark.parametrize(
    ("drop_at", "apps"),
    [
        pytest.param("kubectl apply", _YAML_FIRST_APPS, id="yaml"),
        pytest.param("helm upgrade", _HELM_FIRST_APPS, id="helm"),
    ],
)
def test_deploy_cli_lost_connection_runs_failure_hooks_then_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drop_at: str, apps: str
) -> None:
    # Shell hooks are refused under a tunnel, so this deploys without one.
    # The second app hook needs the lost cluster and fails; that must not keep
    # the group hook from running or let the next app start.
    hooks = (
        ", hooks: {post_deploy: [notify deployed], "
        "on_deploy_failure: [notify app, kubectl rollout undo]}}\n"
    )
    first, second = apps.removeprefix("apps:\n").splitlines(keepends=True)
    apps = (
        "hooks: {deploy: {post: [notify done], on_failure: [notify group]}}\n"
        "apps:\n" + first.replace("}\n", hooks) + second.replace("}\n", hooks)
    )

    result, calls, _ = _deploy_via_tunnel(
        tmp_path, monkeypatch, tunnel_drops_at=drop_at, apps=apps, tunnel=False
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit), result.output
    steps = [
        " ".join(argv[:2]) for argv in calls if argv[0] == "notify" or _api_step(argv)
    ]
    assert steps[steps.index(drop_at) :] == [
        drop_at,
        "notify app",
        "kubectl rollout",
        "notify group",
    ]
    assert "❌ App group 'root' deployed: 0/2 apps" in result.output
