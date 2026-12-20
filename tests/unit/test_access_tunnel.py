"""Regression coverage for tunnel configuration and process ownership."""

import json
import signal
import subprocess

from click.testing import CliRunner

from sbkube.commands import access_tunnel


def configure(tmp_path, monkeypatch, **changes):
    route = {
        "ssh": "cluster-host",
        "remote": "192.0.2.1:6443",
        "via": ["direct", "cf"],
        "local_port": 17101,
    }
    route.update(changes)
    config = tmp_path / "tunnels.json"
    config.write_text(json.dumps({"clusters": {"demo": route}}))
    monkeypatch.setenv("SBKUBE_TUNNEL_CONFIG", str(config))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return config


def test_invalid_ssh_option_and_remote_port_rejected(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch, ssh="-oProxyCommand=bad")
    result = CliRunner().invoke(access_tunnel.tunnel, ["list"])
    assert result.exit_code != 0
    assert "invalid SSH host" in result.output
    configure(tmp_path, monkeypatch, remote="192.0.2.1:99999")
    result = CliRunner().invoke(access_tunnel.tunnel, ["list"])
    assert result.exit_code != 0
    assert "invalid remote port" in result.output


def test_unmanaged_listener_is_reported_busy(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    monkeypatch.setattr(access_tunnel, "_listening", lambda port: True)
    result = CliRunner().invoke(access_tunnel.tunnel, ["status", "demo"])
    assert result.exit_code == 0
    assert "busy (unmanaged)" in result.output


def test_default_transport_and_explicit_direct(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch, via=["direct", "wg"], default_via="wg")
    monkeypatch.setattr(access_tunnel, "_listening", lambda port: True)
    runner = CliRunner()
    for flags in ([], ["--direct"]):
        result = runner.invoke(access_tunnel.tunnel, ["up", "demo", *flags])
        assert "already in use" in result.output
    result = runner.invoke(access_tunnel.tunnel, ["up", "demo", "--direct", "--wg"])
    assert "Choose only one" in result.output
    configure(tmp_path, monkeypatch, default_via="wg")
    result = runner.invoke(access_tunnel.tunnel, ["up", "demo"])
    assert "invalid default transport" in result.output


def test_json_status_refuses_to_label_unmanaged_listener(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    monkeypatch.setattr(access_tunnel, "_listening", lambda port: True)
    result = CliRunner().invoke(access_tunnel.tunnel, ["status", "demo", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)[0]["via"] is None


def test_unrelated_listener_is_not_accepted_as_own(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    monkeypatch.setattr(access_tunnel, "_listening", lambda port: False)
    monkeypatch.setattr(access_tunnel, "_owned_listener", lambda pid, port: False)

    class Child:
        pid = 12345
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            self.returncode = -signal.SIGTERM

        def wait(self, timeout):
            return self.returncode

    monkeypatch.setattr(
        access_tunnel.subprocess, "Popen", lambda *args, **kwargs: Child()
    )
    monkeypatch.setattr(access_tunnel.time, "sleep", lambda seconds: None)
    result = CliRunner().invoke(access_tunnel.tunnel, ["up", "demo"])
    assert result.exit_code != 0
    assert not list((tmp_path / "sbkube" / "tunnels").glob("*.json"))


def test_down_uses_recorded_identity_when_config_removed(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    state_dir = tmp_path / "sbkube" / "tunnels"
    state_dir.mkdir(parents=True)
    (state_dir / "demo.json").write_text(
        json.dumps(
            {"pid": 12345, "identity": "original", "port": 17101, "via": "direct"}
        )
    )
    identities = iter(["original", None])
    monkeypatch.setattr(access_tunnel, "_identity", lambda pid: next(identities))
    signals = []
    monkeypatch.setattr(
        access_tunnel.os, "kill", lambda pid, sig: signals.append((pid, sig))
    )
    monkeypatch.setenv("SBKUBE_TUNNEL_CONFIG", str(tmp_path / "missing"))
    result = CliRunner().invoke(access_tunnel.tunnel, ["down", "demo"])
    assert result.exit_code == 0
    assert signals == [(12345, signal.SIGTERM)]
    assert not (state_dir / "demo.json").exists()


def test_identity_uses_c_locale_and_untruncated_command(monkeypatch):
    monkeypatch.setenv("LC_ALL", "ko_KR.UTF-8")

    def run(argv, **kwargs):
        assert "-ww" in argv
        assert kwargs["env"]["LC_ALL"] == "C"
        return subprocess.CompletedProcess(argv, 0, "stable identity\n")

    monkeypatch.setattr(access_tunnel.subprocess, "run", run)
    assert access_tunnel._identity(12345) == "stable identity"


def test_korean_legacy_record_survives_status_and_down_waits_for_exit(
    tmp_path, monkeypatch
):
    configure(tmp_path, monkeypatch)
    directory = tmp_path / "sbkube/tunnels"
    directory.mkdir(parents=True)
    path = directory / "demo.json"
    old = "2026년 12월 13일 일요일 13시 46분 49초 ssh -N demo"
    canonical = "Sun Dec 13 13:46:49 2026 ssh -N demo"
    text = json.dumps(
        {
            "pid": 12345,
            "identity": old,
            "port": 17101,
            "via": "direct",
            "ssh": "cluster-host",
            "remote": "192.0.2.1:6443",
        }
    )
    path.write_text(text)
    signals = []
    polls = []

    def identity(pid, *, locale="C"):
        assert pid == 12345
        if signals:
            polls.append(pid)
            return canonical if len(polls) == 1 else None
        return old if locale == "ko_KR.UTF-8" else canonical

    monkeypatch.setattr(access_tunnel, "_identity", identity)
    monkeypatch.setattr(access_tunnel, "_owned_listener", lambda pid, port: True)
    monkeypatch.setattr(
        access_tunnel.os, "kill", lambda pid, sig: signals.append((pid, sig))
    )
    monkeypatch.setattr(access_tunnel.time, "sleep", lambda _: None)
    runner = CliRunner()
    result = runner.invoke(access_tunnel.tunnel, ["status", "demo", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)[0]["managed_open"] is True
    assert path.read_text() == text
    assert not signals
    result = runner.invoke(access_tunnel.tunnel, ["down", "demo"])
    assert result.exit_code == 0, result.output
    assert signals == [(12345, signal.SIGTERM)]
    assert polls == [12345, 12345]
    assert not path.exists()


def test_changed_identity_never_signals_or_removes_state(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    directory = tmp_path / "sbkube/tunnels"
    directory.mkdir(parents=True)
    path = directory / "demo.json"
    signals = []
    monkeypatch.setattr(access_tunnel.os, "kill", lambda *args: signals.append(args))
    for extra, values in [
        ({}, ["current", "current", "different"]),
        ({}, ["current", "current", "legacy", "replacement"]),
        ({"identity_format": "ps-c-wide-v1"}, ["current"]),
    ]:
        text = json.dumps(dict(pid=12345, identity="legacy", **extra))
        path.write_text(text)
        replies = iter(values)
        monkeypatch.setattr(
            access_tunnel, "_identity", lambda *a, replies=replies, **kw: next(replies)
        )
        result = CliRunner().invoke(access_tunnel.tunnel, ["down", "demo"])
        assert "Stale or changed" in result.output
        assert path.read_text() == text
        assert not signals
