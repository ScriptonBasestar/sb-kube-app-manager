"""Read-only cluster access using a caller-selected kubeconfig and context."""

import json
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import click

from sbkube.commands.access_tunnel import _route, require_wireguard_tunnel
from sbkube.utils.access_admin import cluster_ca
from sbkube.utils.access_issue import TokenIssueError
from sbkube.utils.access_kubeconfig import (
    KubeconfigError,
    context_cluster,
    entries,
    read_kubeconfig,
)


def _selection(ctx: click.Context, cluster: str, via: str) -> tuple[list[str], str]:
    options = ctx.find_root().obj or {}
    filename = options.get("kubeconfig")
    context = options.get("context")
    if not filename or not context:
        raise click.ClickException("Pass global --kubeconfig and --context explicitly.")
    config_path = Path(filename).expanduser()
    overrides, server = api_route(config_path, context, cluster, via)
    return [
        "kubectl",
        "--kubeconfig",
        str(config_path),
        "--context",
        context,
        *overrides,
    ], server


def api_route(
    config_path: Path, context: str, cluster: str, via: str
) -> tuple[list[str], str]:
    """Resolve transport overrides while preserving the cluster TLS identity."""
    try:
        config = read_kubeconfig(config_path)
        cluster_name, cluster_data = context_cluster(config, context, config_path)
    except KubeconfigError as exc:
        raise click.ClickException(str(exc)) from exc
    if cluster_name not in {cluster, f"{cluster}-tunnel"}:
        raise click.ClickException(
            f"Context {context!r} refers to cluster {cluster_name!r}, not {cluster!r}."
        )
    if cluster_data.get("insecure-skip-tls-verify"):
        raise click.ClickException("The selected kubeconfig disables TLS verification.")
    server = str(cluster_data["server"])
    try:
        parsed = urlsplit(server)
        valid_server = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
        # Accessing port validates malformed or out-of-range ports.
        _ = parsed.port
    except ValueError as exc:
        raise click.ClickException(
            "The selected cluster server is not a valid HTTPS URL."
        ) from exc
    if not valid_server:
        raise click.ClickException(
            "The selected cluster server must be an HTTPS URL without query or fragment."
        )
    if via == "direct" and cluster_name == f"{cluster}-tunnel":
        raise click.ClickException(
            "The selected context targets a tunnel; select the direct context or --via tunnel."
        )
    args: list[str] = []
    if via == "tunnel":
        port = _route(cluster)["local_port"]
        tls_name = cluster_data.get("tls-server-name") or parsed.hostname
        if cluster_name.endswith("-tunnel") and not cluster_data.get("tls-server-name"):
            try:
                _, direct = context_cluster(config, cluster, config_path)
            except KubeconfigError as exc:
                raise click.ClickException(
                    "Tunnel context has no TLS server name and no direct context to derive it."
                ) from exc
            direct_server = urlsplit(str(direct["server"]))
            if direct_server.scheme != "https" or not direct_server.hostname:
                raise click.ClickException(
                    "The direct cluster server must be an HTTPS URL."
                )
            tls_name = direct.get("tls-server-name") or direct_server.hostname
        if not isinstance(tls_name, str) or not tls_name:
            raise click.ClickException("Cannot determine the original TLS server name.")
        server = f"https://127.0.0.1:{port}{parsed.path}"
        args.extend(["--server", server, "--tls-server-name", tls_name])
    return args, server


def wireguard_route(config_path: Path, context: str) -> tuple[str, str]:
    """Resolve the registered listener and retain the source cluster's TLS identity."""
    try:
        config = read_kubeconfig(config_path)
        name, cluster = context_cluster(config, context, config_path)
        context_entry = next(row for row in entries(config, "contexts") if row.get("name") == context)
        user_name = context_entry["context"].get("user")
        users = [row.get("user") for row in entries(config, "users") if row.get("name") == user_name]
        if (
            not isinstance(user_name, str)
            or not user_name
            or len(users) != 1
            or not isinstance(users[0], dict)
            or not users[0]
            or not set(users[0]) <= {
                "client-certificate", "client-certificate-data", "client-key",
                "client-key-data", "token", "tokenFile",
            }
        ):
            raise click.ClickException("scoped access requires a local static issuer credential")
        if cluster.get("proxy-url") or cluster.get("insecure-skip-tls-verify"):
            raise click.ClickException("scoped access requires direct CA-authenticated TLS")
        cluster_ca(cluster, config_path)
    except (KubeconfigError, TokenIssueError) as exc:
        raise click.ClickException(str(exc)) from exc
    registered = name.removesuffix("-tunnel")
    port = require_wireguard_tunnel(registered)
    flags, server = api_route(config_path, context, registered, "tunnel")
    if name.endswith("-tunnel") and cluster["server"] != server:
        raise click.ClickException("issuer tunnel context does not match the registered endpoint")
    if server != f"https://127.0.0.1:{port}":
        raise click.ClickException("scoped access requires the registered loopback endpoint")
    return server, flags[flags.index("--tls-server-name") + 1]


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # noqa: S603
            args, capture_output=True, text=True, timeout=15, check=False
        )
    except FileNotFoundError as exc:
        raise click.ClickException("kubectl is not installed or not on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise click.ClickException("Kubernetes API request timed out.") from exc


def _failure(result: subprocess.CompletedProcess[str]) -> click.ClickException:
    message = result.stderr.strip() or f"kubectl exited {result.returncode}"
    return click.ClickException(message)


@click.command(name="route")
@click.option("--cluster", required=True, help="Registered cluster name.")
@click.option(
    "--via",
    type=click.Choice(["direct", "tunnel"]),
    required=True,
)
@click.pass_context
def route(ctx: click.Context, cluster: str, via: str) -> None:
    """Print kubectl transport overrides as a JSON array."""
    args, _ = _selection(ctx, cluster, via)
    click.echo(json.dumps(args[5:]))


@click.command(name="doctor")
@click.option("--cluster", required=True, help="Registered cluster name.")
@click.option(
    "--via",
    type=click.Choice(["direct", "tunnel"]),
    default="direct",
    show_default=True,
)
@click.pass_context
def doctor(ctx: click.Context, cluster: str, via: str) -> None:
    """Check the selected API route and credential without changing kubeconfig."""
    args, server = _selection(ctx, cluster, via)
    click.echo(
        f"Cluster: {cluster}; context: {ctx.find_root().obj['context']}; route: {via}"
    )
    click.echo(f"API: {server}")
    if via == "tunnel":
        port = urlsplit(server).port
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass
        except OSError as exc:
            preferred = _route(cluster).get("default_via", "direct")
            raise click.ClickException(
                f"Tunnel listener is unavailable at {server}; run sbkube access tunnel up {cluster} "
                f"(configured default: {preferred})."
            ) from exc
    result = _run([*args, "--request-timeout=8s", "get", "--raw=/readyz"])
    if result.returncode:
        raise _failure(result)
    click.echo(
        f"API readiness: {result.stdout.strip()} (readiness may permit anonymous access)"
    )


def _resource_projection(raw: str, namespace: str, selected: tuple[str, ...]) -> dict:
    """Project selected resources without exposing pod specifications or addresses."""
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("expected Kubernetes List")
        expected_kinds = {"List"}
        if len(selected) == 1:
            expected_kinds.add({"pod": "PodList", "service": "ServiceList"}[selected[0]])
        if payload.get("kind") not in expected_kinds:
            raise ValueError("unexpected Kubernetes List kind")
        items = payload["items"]
        if not isinstance(items, list):
            raise ValueError("invalid items")
        result = {"schema_version": 1, "namespace": namespace, "pods": [], "services": []}
        seen = set()
        for item in items:
            kind = item["kind"]
            key = {"Pod": "pod", "Service": "service"}.get(kind)
            meta = item["metadata"]
            name = meta["name"]
            if (key not in selected or meta["namespace"] != namespace
                    or not isinstance(name, str) or not name or (key, name) in seen):
                raise ValueError("unexpected resource")
            seen.add((key, name))
            if key == "pod":
                status = item["status"]
                phase = status["phase"]
                conditions = status.get("conditions", [])
                if not isinstance(phase, str) or not isinstance(conditions, list):
                    raise ValueError("invalid pod status")
                ready_conditions = [c for c in conditions if c.get("type") == "Ready"]
                if len(ready_conditions) > 1 or any(c.get("status") not in {"True", "False", "Unknown"} for c in ready_conditions):
                    raise ValueError("invalid readiness")
                ready = phase == "Running" and bool(ready_conditions) and ready_conditions[0]["status"] == "True"
                result["pods"].append({"name": name, "ready": ready})
            else:
                ports = item["spec"].get("ports", [])
                if not isinstance(ports, list):
                    raise ValueError("invalid service ports")
                tcp = []
                for port in ports:
                    number = port["port"]
                    protocol = port.get("protocol", "TCP")
                    if type(number) is not int or not 1 <= number <= 65535 or protocol not in {"TCP", "UDP", "SCTP"}:
                        raise ValueError("invalid service port")
                    if protocol == "TCP":
                        tcp.append(number)
                result["services"].append({"name": name, "tcp_ports": sorted(set(tcp))})
        return result
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise click.ClickException("Invalid Kubernetes resource observation.") from exc


@click.command(name="resources")
@click.option("--cluster", required=True, help="Registered cluster name.")
@click.option("--namespace", required=True, help="Namespace to inspect.")
@click.option(
    "--via",
    type=click.Choice(["direct", "tunnel"]),
    default="direct",
    show_default=True,
)
@click.option("--resource", "selected", type=click.Choice(["pod", "service"]), multiple=True,
              help="Restrict observation to a resource type. Repeat to select both.")
@click.option("--output", type=click.Choice(["text", "json"]), default="text", show_default=True,
              help="Use JSON for the bounded pod and service observation.")
@click.pass_context
def resources(ctx: click.Context, cluster: str, namespace: str, via: str,
              selected: tuple[str, ...], output: str) -> None:
    """List resources with the selected credential, optionally as bounded JSON."""
    if len(set(selected)) != len(selected):
        raise click.UsageError("Each resource type may be selected once.")
    if output == "json" and not selected:
        raise click.UsageError("JSON output requires at least one --resource.")
    args, _ = _selection(ctx, cluster, via)
    resources_arg = ",".join(selected) if selected else "deployment,pod,service,pvc"
    command = [*args, "--request-timeout=8s", "-n", namespace, "get", resources_arg]
    if output == "json":
        command.extend(["-o", "json"])
    result = _run(command)
    if result.returncode:
        raise _failure(result)
    if output == "json":
        click.echo(json.dumps(_resource_projection(result.stdout, namespace, selected)))
    else:
        click.echo(result.stdout, nl=False)
