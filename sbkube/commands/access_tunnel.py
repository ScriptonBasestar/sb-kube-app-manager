"""Manage Kubernetes API tunnels without changing the current kube context."""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import click


def _config() -> dict:
    config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    filename = Path(
        os.environ.get("SBKUBE_TUNNEL_CONFIG") or config_dir / "sbkube/tunnels.json"
    ).expanduser()
    try:
        data = json.loads(filename.read_text())
        clusters = data["clusters"]
        if not isinstance(clusters, dict):
            raise ValueError("clusters must be an object")
        return clusters
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise click.ClickException(
            f"Cannot read tunnel configuration {filename}: {exc}"
        ) from exc


def _validate_name(cluster: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", cluster):
        raise click.ClickException("Invalid cluster name")


def _route(cluster: str) -> dict:
    _validate_name(cluster)
    clusters = _config()
    if cluster not in clusters or not isinstance(clusters[cluster], dict):
        raise click.ClickException(f"Unknown tunnel cluster: {cluster}")
    route = dict(clusters[cluster])
    override = os.environ.get("SBKUBE_TUNNEL_PORT")
    if override is not None:
        if not override.isascii() or not override.isdecimal():
            raise click.ClickException("SBKUBE_TUNNEL_PORT must be a port number")
        route["local_port"] = int(override)
    host, remote, via, port = (
        route.get(k) for k in ("ssh", "remote", "via", "local_port")
    )
    if not isinstance(host, str) or not re.fullmatch(
        r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*", host
    ):
        raise click.ClickException(f"{cluster}: invalid SSH host")
    if not isinstance(remote, str) or not re.fullmatch(
        r"[a-zA-Z0-9_.-]+:[0-9]+", remote
    ):
        raise click.ClickException(f"{cluster}: invalid remote endpoint")
    if not 1 <= int(remote.rsplit(":", 1)[1]) <= 65535:
        raise click.ClickException(f"{cluster}: invalid remote port")
    if not isinstance(via, list) or not all(
        isinstance(item, str) and item in {"direct", "cf", "wg", "cf-tcp"}
        for item in via
    ):
        raise click.ClickException(f"{cluster}: invalid transports")
    default_via = route.get("default_via")
    if default_via is not None and (not isinstance(default_via, str) or default_via not in via):
        raise click.ClickException(f"{cluster}: invalid default transport")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise click.ClickException(f"{cluster}: invalid local port")
    return route


def _state_dir() -> Path:
    root = (
        Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser()
        / "sbkube"
        / "tunnels"
    )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


@contextmanager
def _locked(cluster: str) -> Iterator[Path]:
    _validate_name(cluster)
    try:
        import fcntl
    except ImportError as exc:
        raise click.ClickException(
            "Tunnel lifecycle requires POSIX file locking"
        ) from exc
    root = _state_dir()
    with (root / f"{cluster}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield root / f"{cluster}.json"
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _identity(pid: int, *, locale: str | None = "C") -> str | None:
    # lstart uses the caller's locale by default. Never accept a truncated argv.
    result = subprocess.run(
        ["ps", "-ww", "-p", str(pid), "-o", "lstart=", "-o", "command="],
        env={**os.environ, "LC_ALL": locale} if locale else None,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _record(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text())
        pid = record["pid"]
        identity = record["identity"]
        if (
            isinstance(pid, bool)
            or not isinstance(pid, int)
            or pid <= 1
            or not isinstance(identity, str)
        ):
            raise ValueError("invalid process identity")
        actual = _identity(pid)
        if actual is None:
            path.unlink()
            return None
        if actual != identity and "identity_format" not in record:
            # Older macOS records used the creating shell's date format. Match
            # the complete legacy identity and recheck the original process.
            legacy_match = any(
                _identity(pid, locale=lang) == identity for lang in (None, "ko_KR.UTF-8")
            )
            if legacy_match and _identity(pid) == actual:
                # Keep the file intact. down() polls using the canonical format.
                return {**record, "identity": actual}
        if actual != identity:
            raise click.ClickException(
                f"Stale or changed tunnel process identity in {path}; inspect it before removal"
            )
        return record
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise click.ClickException(f"Invalid tunnel state {path}: {exc}") from exc


def _listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _owned_listener(pid: int, port: int) -> bool:
    try:
        result = subprocess.run(
            [
                "lsof",
                "-nP",
                "-a",
                "-p",
                str(pid),
                f"-iTCP:{port}",
                "-sTCP:LISTEN",
                "-t",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise click.ClickException(
            f"lsof is required to verify tunnel ownership: {exc}"
        ) from exc
    if result.returncode not in (0, 1):
        raise click.ClickException(f"lsof failed: {result.stderr.strip()}")
    return str(pid) in result.stdout.splitlines()


def _write_record(path: Path, record: dict) -> None:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as file:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _run(args: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise click.ClickException(f"Command failed: {args[0]}: {exc}") from exc


@click.group(name="tunnel")
def tunnel() -> None:
    """Manage a registered API tunnel."""


@tunnel.command("list")
def list_tunnels() -> None:
    for cluster in sorted(_config()):
        route = _route(cluster)
        click.echo(
            f"{cluster} ssh={route['ssh']} via={','.join(route['via'])} remote={route['remote']} local=127.0.0.1:{route['local_port']} cf-tcp={route.get('cf_tcp_hostname', '-')}"
        )


def _managed_transport(name: str, route: dict, state: Path) -> str | None:
    record = _record(state)
    if record is None:
        return None
    transport = record.get("via")
    if (
        transport not in route["via"]
        or record.get("port") != route["local_port"]
        or record.get("ssh") != route["ssh"]
        or record.get("remote") != route["remote"]
        or record.get("cf_tcp_hostname") != route.get("cf_tcp_hostname")
    ):
        raise click.ClickException(f"{name}: recorded tunnel does not match configured route")
    if not _owned_listener(record["pid"], route["local_port"]):
        raise click.ClickException(f"{name}: recorded process does not own its listener")
    return transport


def require_wireguard_tunnel(name: str) -> int:
    """Verify the registered process and its listener without starting a tunnel."""
    route = _route(name)
    with _locked(name) as state:
        if _managed_transport(name, route, state) != "wg":
            raise click.ClickException(f"{name}: an active managed WireGuard tunnel is required")
    return route["local_port"]


@tunnel.command()
@click.argument("cluster", required=False)
@click.option("--json", "json_output", is_flag=True)
def status(cluster: str | None, json_output: bool) -> None:
    names = [cluster] if cluster else sorted(_config())
    reports = []
    for name in names:
        route = _route(name)
        with _locked(name) as state:
            transport = _managed_transport(name, route, state)
            port = route["local_port"]
            if transport is not None:
                state_text = f"open (managed, port {port})"
            else:
                state_text = "busy (unmanaged)" if _listening(port) else "closed"
            reports.append({"cluster": name, "port": port, "state": state_text,
                            "via": transport, "managed_open": transport is not None})
            if not json_output:
                click.echo(f"{name} 127.0.0.1:{port} {state_text} via={transport or '-'}")
    if json_output:
        click.echo(json.dumps(reports))


@tunnel.command()
@click.argument("cluster")
@click.option("--direct", is_flag=True)
@click.option("--cf", "cf", is_flag=True)
@click.option("--wg", "wg", is_flag=True)
@click.option("--cf-tcp", "cf_tcp", is_flag=True)
def up(cluster: str, direct: bool, cf: bool, wg: bool, cf_tcp: bool) -> None:
    selected = [
        name
        for name, enabled in (("direct", direct), ("cf", cf), ("wg", wg), ("cf-tcp", cf_tcp))
        if enabled
    ]
    if len(selected) > 1:
        raise click.UsageError("Choose only one transport")
    route = _route(cluster)
    via = selected[0] if selected else route.get("default_via", "direct")
    if via not in route["via"]:
        raise click.UsageError(f"{cluster} does not support {via}")
    port = route["local_port"]
    with _locked(cluster) as state:
        record = _record(state)
        if record:
            if (
                record["port"] != port
                or record["via"] != via
                or record.get("ssh") != route["ssh"]
                or record.get("remote") != route["remote"]
                or record.get("cf_tcp_hostname") != route.get("cf_tcp_hostname")
                or not _owned_listener(record["pid"], port)
            ):
                raise click.ClickException(
                    f"{cluster}: recorded tunnel does not match requested route"
                )
            click.echo(f"{cluster} already open on 127.0.0.1:{port}")
            return
        if _listening(port):
            raise click.ClickException(f"127.0.0.1:{port} is already in use")
        if via == "cf-tcp":
            hostname = route.get("cf_tcp_hostname")
            if not isinstance(hostname, str) or not re.fullmatch(
                r"[a-zA-Z0-9.-]+", hostname
            ):
                raise click.ClickException(
                    f"{cluster}: invalid Cloudflare Access hostname"
                )
            try:
                token = subprocess.run(
                    ["cloudflared", "access", "token", f"-app=https://{hostname}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except OSError as exc:
                raise click.ClickException(f"cloudflared unavailable: {exc}") from exc
            if token.returncode:
                _run(["cloudflared", "access", "login", f"https://{hostname}"])
            args = [
                "cloudflared",
                "access",
                "tcp",
                "--hostname",
                hostname,
                "--url",
                f"127.0.0.1:{port}",
            ]
        else:
            host = route["ssh"] + (f"-{via}" if via != "direct" else "")
            args = [
                "ssh",
                "-N",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "ControlMaster=no",
                "-o",
                "ControlPath=none",
                "-o",
                "ServerAliveInterval=30",
                "-o",
                "ServerAliveCountMax=3",
                "-L",
                f"127.0.0.1:{port}:{route['remote']}",
                host,
            ]
        log = state.with_suffix(".log")
        try:
            with log.open("ab") as output:
                process = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    start_new_session=True,
                )
        except OSError as exc:
            raise click.ClickException(f"Cannot start {args[0]}: {exc}") from exc
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise click.ClickException(
                        f"Tunnel exited with status {process.returncode}; see {log}"
                    )
                if _owned_listener(process.pid, port):
                    identity = _identity(process.pid)
                    if not identity:
                        raise click.ClickException(
                            "Cannot establish tunnel process identity"
                        )
                    _write_record(
                        state,
                        {
                            "pid": process.pid,
                            "identity": identity,
                            "identity_format": "ps-c-wide-v1",
                            "port": port,
                            "via": via,
                            "ssh": route["ssh"],
                            "remote": route["remote"],
                            "cf_tcp_hostname": route.get("cf_tcp_hostname"),
                        },
                    )
                    click.echo(f"{cluster} open on 127.0.0.1:{port} via {via}")
                    return
                time.sleep(0.1)
            raise click.ClickException(
                f"Tunnel did not open 127.0.0.1:{port}; see {log}"
            )
        except BaseException:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            raise


@tunnel.command()
@click.argument("cluster")
def down(cluster: str) -> None:
    with _locked(cluster) as state:
        record = _record(state)
        if not record:
            click.echo(f"{cluster} is not managed by sbkube")
            return
        os.kill(record["pid"], signal.SIGTERM)
        for _ in range(50):
            if _identity(record["pid"]) != record["identity"]:
                state.unlink()
                click.echo(f"{cluster} closed")
                return
            time.sleep(0.1)
        raise click.ClickException(
            f"{cluster}: tunnel process did not exit; state preserved"
        )
