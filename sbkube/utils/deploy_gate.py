"""Pre-run deploy gate for every cluster-mutating sbkube command.

A repository opts in by placing ``sbkube-gate.yaml`` files::

    # <workspace root>/sbkube-gate.yaml  (next to .sbkube-workspace) -- global
    deploy_gate:
      command: "uv run scripts/full_ci_gate.py gate"
      mode: enforce            # enforce | warn | off
      timeout: 60              # optional, seconds; expiry refuses (enforce) or warns
      precedence: asymmetric   # asymmetric | individual | global (global file only)
      allow_override: false    # global file only

    # <phase or app-group dir>/sbkube-gate.yaml -- individual
    deploy_gate:
      mode: off

Design notes
------------
* **One enforcement policy.** :class:`sbkube.cli.SbkubeGroup` wraps the callback
  of every command listed in :data:`CLUSTER_MUTATING_COMMANDS` when it is
  registered. Commands do not call the gate themselves, so a new command cannot
  forget it; ``tests/unit/utils/test_deploy_gate.py`` fails when a registered
  command is classified neither as mutating nor as read-only.
  Enforced apply/deploy app groups additionally pass their resolved inputs to
  the same policy engine before hooks or writes. This never replaces the early
  gate or grants a scoped exception.
* **Gate files are separate from ``sbkube.yaml``.** The gate files can then be
  edit-protected without protecting every app configuration.
* **No file, no gate.** Without any ``sbkube-gate.yaml`` the commands behave
  exactly as before.
* **``mode`` has no default.** ``settings_merger`` drops child values equal to a
  field default, so a defaulted ``mode`` would make an individual ``off``
  indistinguishable from "unset". Here an unset ``mode`` is ``None`` and the
  precedence rules below decide explicitly.
* **Fail closed.** An unreadable or invalid gate file refuses the command.
* **No environment bypass.** Skipping requires ``--skip-deploy-gate=<reason>``
  from an interactive terminal and is recorded in the state DB. An environment
  variable would leak into agent shells through ``.envrc``.
* **Agent grants bind to a process, not an identifier.** When the global file
  sets ``agent_grant``, a human may run ``sbkube gate grant --pid <PID>`` from
  a terminal; the gate then passes for commands that descend from that process
  (matched by PID and start time) until ``ttl`` expires or, for
  ``ttl: unlimited``, until the process ends. Session identifiers such as
  ``CLAUDE_CODE_SESSION_ID`` or ``getsid`` are not used: an environment value
  can be copied, and agent tool calls do not share a session id.
"""

from __future__ import annotations

import contextvars
import getpass
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import click

from sbkube.exceptions import SbkubeError
from sbkube.utils.datetime_utils import utc_now
from sbkube.utils.deploy_deadline import budgeted_run, deploy_deadline_scope
from sbkube.utils.deploy_gate_config import (
    GATE_FILE_NAME,
    DeployGateFile,
    DeployGateSettings,
    GateFiles,
    GateSource,
    ResolvedGate,
    find_gate_files,
    load_gate_file,
    resolve_gate,
)
from sbkube.utils.deploy_plan import ResolvedExecutionContext

__all__ = [
    "ACCESS_MUTATING_OPERATIONS",
    "CLUSTER_MUTATING_COMMANDS",
    "GATE_FILE_NAME",
    "READ_ONLY_COMMANDS",
    "DeployGateError",
    "DeployGateFile",
    "DeployGateSettings",
    "GateFiles",
    "GateSource",
    "ResolvedGate",
    "find_gate_files",
    "install_gate",
    "is_gated",
    "load_gate_file",
    "resolve_gate",
    "run_gate",
]

SKIP_OPTION_NAME = "skip_deploy_gate"

# Commands that change cluster state. Every registered command must appear in
# exactly one of these two sets (enforced by tests).
CLUSTER_MUTATING_COMMANDS: frozenset[str] = frozenset(
    {"deploy", "apply", "upgrade", "delete", "rollback", "migrate"}
)
READ_ONLY_COMMANDS: frozenset[str] = frozenset(
    {
        "prepare",
        "build",
        "template",
        "status",
        "history",
        "init",
        "check-updates",
        "validate",
        "version",
        "doctor",
        "gate",
        "access",
        "workers",
    }
)

# The access group itself performs no mutation; its children are classified here.
ACCESS_MUTATING_OPERATIONS = frozenset({"access-init", "access-revoke"})


# Gated callbacks running in the current invocation context. ``apply`` runs
# ``deploy`` in-process (``ctx.invoke``, workspace worker threads); only the
# outermost gated command runs the preflight gate. Resolved app-group checks
# are separate and must not be suppressed by callback nesting. Per context so independent
# invocations (e.g. library callers using threads) each run their own gate.
# Worker threads do not inherit context variables: submit work to them through
# ``contextvars.copy_context().run`` so nested commands see the outer depth.
_gate_depth: contextvars.ContextVar[int] = contextvars.ContextVar(
    "sbkube_gate_depth", default=0
)
_recorded_human_skip: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "sbkube_recorded_human_skip", default=False
)


@dataclass
class _StrictInvocation:
    config_file: Path
    app_name: str
    preflight_passed: bool = False
    resolved_plan: ResolvedExecutionContext | None = None


_strict_invocation: contextvars.ContextVar[_StrictInvocation | None] = contextvars.ContextVar(
    "sbkube_strict_resolved_gate", default=None
)


def strict_resolved_gate_required() -> bool:
    return _strict_invocation.get() is not None


def require_strict_resolved_gate(plan: ResolvedExecutionContext | None) -> None:
    """Require both genuine command successes for this exact invocation/plan."""
    strict = _strict_invocation.get()
    if strict is not None:
        if not strict.preflight_passed or plan is None or strict.resolved_plan is not plan:
            raise DeployGateError("Strict deploy requires its preflight and resolved gate success")
        plan.verify()


class DeployGateError(SbkubeError):
    """Raised when the deploy gate refuses a command."""


def gate_start_directory(command_name: str, params: dict[str, Any]) -> Path:
    """Directory from which gate files are looked up for a parsed command."""
    if command_name == "rollback":
        # A rollback acts on a recorded deployment, not on --base-dir/--app-dir
        # (those only feed --list), so look up where it was deployed from.
        recorded = _recorded_app_dir(params.get("deployment_id"))
        if recorded is not None:
            return recorded
        return Path(params.get("base_dir") or ".") / (params.get("app_dir") or ".")
    config_file = params.get("config_file")
    if config_file:
        return Path(config_file).parent
    target = params.get("target")
    if target:
        return Path(target)
    return Path.cwd()


def _recorded_app_dir(deployment_id: str | None) -> Path | None:
    if not deployment_id:
        return None
    from sbkube.state.database import DeploymentDatabase

    deployment = DeploymentDatabase().get_deployment(deployment_id)
    if deployment is None:
        return None
    app_dir = Path(deployment.app_config_dir)
    return app_dir if app_dir.is_absolute() and app_dir.is_dir() else None


def gate_operation(command_name: str, params: dict[str, Any]) -> str:
    """Operation name passed to the gate command."""
    if command_name == "apply" and params.get("prune_disabled"):
        return "prune"
    return command_name


def is_non_mutating_invocation(command_name: str, params: dict[str, Any]) -> bool:
    """Dry runs and listings do not change the cluster and are not gated."""
    if params.get("dry_run"):
        return True
    if command_name == "access-init" and params.get("print_only"):
        return True
    return command_name == "rollback" and bool(params.get("list_points"))


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def require_human_terminal(
    command: str, interactive: Callable[[], bool] = _is_interactive
) -> None:
    """Refuse ``command`` unless a person is at the terminal (stdin, stderr TTY).

    A guard against mistakes by automation, not a security boundary: an agent
    with the same uid can allocate a pty.
    """
    if not interactive():
        raise click.UsageError(
            f"{command} is only accepted from an interactive terminal "
            "(stdin and stderr must be a TTY)."
        )


def _warn(message: str) -> None:
    # stderr keeps machine-readable stdout (--format json/yaml/llm) intact.
    click.secho(f"⚠️  {message}", fg="yellow", err=True)


def _operator() -> str | None:
    try:
        return getpass.getuser()
    except OSError:  # no USER/LOGNAME and no passwd entry (containers)
        return None


def record_gate_skip(
    *, operation: str, target_dir: Path, reason: str, gate_file: Path | None
) -> None:
    """Persist a human skip in the state DB."""
    from sbkube.state.database import DeploymentDatabase

    DeploymentDatabase().record_deploy_gate_skip(
        operation=operation,
        target_dir=str(target_dir),
        gate_file=str(gate_file) if gate_file else None,
        reason=reason,
        operator=_operator(),
    )


def process_table() -> dict[int, tuple[int, str]]:
    """``pid -> (ppid, start time)`` for every process, from one ``ps`` call.

    The start time (``lstart``, C locale) tells a reused PID apart from the
    process a grant was given to.
    """
    try:
        result = budgeted_run(
            ["ps", "-A", "-o", "pid=,ppid=,lstart="],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError as e:
        raise DeployGateError(f"cannot list processes: {e}") from e
    if result.returncode != 0:
        raise DeployGateError(
            f"cannot list processes: ps exited {result.returncode}: "
            f"{result.stderr.strip()}"
        )
    table: dict[int, tuple[int, str]] = {}
    for line in result.stdout.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
            table[int(fields[0])] = (int(fields[1]), " ".join(fields[2].split()))
    return table


def process_lineage(
    table: dict[int, tuple[int, str]], pid: int
) -> list[tuple[int, str]]:
    """``(pid, start time)`` of ``pid`` and each of its ancestors."""
    lineage: list[tuple[int, str]] = []
    while pid in table and all(pid != seen for seen, _ in lineage):
        parent, started = table[pid]
        lineage.append((pid, started))
        pid = parent
    return lineage


def record_gate_grant(
    *,
    gate_dir: Path,
    pid: int,
    pid_started: str,
    expires_at: datetime | None,
    reason: str,
) -> None:
    """Persist a human agent grant in the state DB."""
    from sbkube.state.database import DeploymentDatabase

    DeploymentDatabase().record_deploy_gate_grant(
        gate_dir=str(gate_dir),
        pid=pid,
        pid_started=pid_started,
        expires_at=expires_at,
        reason=reason,
        operator=_operator(),
    )


def _granted(gate: ResolvedGate) -> str | None:
    """Describe the agent grant covering this process, or ``None``."""
    if gate.agent_grant is None or gate.command_dir is None:
        return None
    from sbkube.state.database import DeploymentDatabase

    now = utc_now()
    grants = DeploymentDatabase().active_deploy_gate_grants(
        str(gate.command_dir.resolve()), now
    )
    if not grants:
        return None
    try:
        lineage = set(process_lineage(process_table(), os.getpid()))
    except DeployGateError as e:
        # Without the process tree no grant can be proven: run the gate.
        _warn(f"agent grant not checked: {e}")
        return None
    for pid, pid_started, expires_at in grants:
        if (pid, pid_started) not in lineage:
            continue
        if expires_at is None:
            return f"until session PID {pid} ends"
        minutes = max(1, int((expires_at - now).total_seconds() // 60))
        return f"for session PID {pid}, {minutes} min left"
    return None


def run_gate(
    command_name: str,
    params: dict[str, Any],
    skip_reason: str | None,
    *,
    interactive: Callable[[], bool] = _is_interactive,
    execution_context: ResolvedExecutionContext | None = None,
) -> str | None:
    """Run the deploy gate for one invocation, raising when it refuses."""
    strict = _strict_invocation.get()
    if strict is not None:
        if command_name != "deploy" or skip_reason is not None or params.get("dry_run"):
            raise DeployGateError("Strict deploy does not permit gate bypasses")
        if execution_context is None:
            if strict.preflight_passed or strict.resolved_plan is not None:
                raise DeployGateError("Strict deploy preflight cannot be replayed")
        elif (
            not strict.preflight_passed or strict.resolved_plan is not None
            or execution_context.operation != "deploy"
            or execution_context.config_file != strict.config_file
            or execution_context.selected_apps != (strict.app_name,)
        ):
            raise DeployGateError("Strict resolved gate differs from its invocation")
    if skip_reason is not None:
        if not skip_reason.strip():
            raise click.UsageError("--skip-deploy-gate requires a non-empty reason.")
        if skip_reason.lstrip().startswith("-"):
            # `--skip-deploy-gate --dry-run` would take the next option as the reason.
            raise click.UsageError(
                "--skip-deploy-gate reason must not start with '-'; "
                "use --skip-deploy-gate=<reason>."
            )
        if not interactive():
            raise click.UsageError(
                "--skip-deploy-gate is only accepted from an interactive terminal "
                "(stdin and stderr must be a TTY)."
            )

    if is_non_mutating_invocation(command_name, params):
        return

    start = gate_start_directory(command_name, params)
    if strict is not None and start.resolve() != strict.config_file.parent:
        raise DeployGateError("Strict deploy target differs from its invocation")
    gate = resolve_gate(*find_gate_files(start))
    if strict is not None and (gate is None or gate.mode != "enforce"):
        raise DeployGateError("Strict deploy requires an enforce gate")
    if gate is None:
        if skip_reason is not None:
            _warn("--skip-deploy-gate ignored: no deploy gate is configured here.")
        return

    for message in gate.warnings:
        _warn(message)
    if gate.mode == "off":
        return

    operation = gate_operation(command_name, params)
    if skip_reason is not None:
        assert gate.command_dir is not None
        gate_file = gate.command_dir / GATE_FILE_NAME
        record_gate_skip(
            operation=operation,
            target_dir=start.resolve(),
            reason=skip_reason.strip(),
            gate_file=gate_file,
        )
        _warn(
            f"deploy gate skipped for '{operation}' by operator: {skip_reason.strip()}"
        )
        return "recorded-human-skip"

    grant = None if strict is not None else _granted(gate)
    if grant is not None:
        _warn(f"deploy gate passed for '{operation}' by agent grant {grant}")
        return

    assert gate.command is not None and gate.command_dir is not None
    argv = [*shlex.split(gate.command), operation]
    env = {
        **{key: value for key, value in os.environ.items() if not key.startswith("SBKUBE_GATE_")},
        "SBKUBE_GATE_OPERATION": operation,
        "SBKUBE_GATE_TARGET": str(start.resolve()),
        "SBKUBE_GATE_PHASE": "resolved" if execution_context is not None else "preflight",
    }
    if execution_context is not None:
        if execution_context.operation != operation or execution_context.config_file.parent != start.resolve():
            raise DeployGateError("Resolved gate context does not match this invocation")
        execution_context.verify()
        env["SBKUBE_GATE_CONTEXT"] = execution_context.payload_json
    try:
        result = budgeted_run(
            argv, cwd=gate.command_dir, env=env, check=False, timeout=gate.timeout
        )
        returncode = result.returncode
        failure = f"exit code {returncode}"
    except subprocess.TimeoutExpired:
        returncode = None
        failure = f"timed out after {gate.timeout:g}s"
    except OSError as e:
        returncode = None
        failure = str(e)

    if returncode == 0:
        if strict is not None:
            if execution_context is None:
                strict.preflight_passed = True
            else:
                execution_context.verify()
                strict.resolved_plan = execution_context
        return
    message = f"deploy gate refused '{operation}' ({failure}): {gate.command}"
    if gate.mode == "warn":
        _warn(f"{message} -- continuing because mode=warn")
        return
    raise DeployGateError(
        f"{message}. Fix the gate condition, or skip it as a human from a terminal "
        f"with --skip-deploy-gate=<reason>."
    )


def resolved_gate_enabled(target: Path) -> bool:
    """Add input guards only to enforce; preserve warn/off execution semantics."""
    if strict_resolved_gate_required():
        return True
    if _recorded_human_skip.get():
        return False
    gate = resolve_gate(*find_gate_files(target))
    return gate is not None and gate.mode == "enforce"


def run_resolved_gate(plan: ResolvedExecutionContext) -> None:
    """Send resolved metadata before hooks/writes, retaining the early gate.

    This deliberately does not use callback-depth suppression: each resolved
    app group needs its own context, including nested in-process deploy calls.
    No grant or full-check exception is created by carrying this metadata.
    """
    if _recorded_human_skip.get() and not strict_resolved_gate_required():
        return
    plan.verify()
    run_gate(
        "apply" if plan.operation == "prune" else plan.operation,
        {"config_file": str(plan.config_file), "prune_disabled": plan.operation == "prune"},
        None,
        execution_context=plan,
    )
    plan.verify()


def gate_callback(
    command_name: str, callback: Callable[..., Any]
) -> Callable[..., Any]:
    """Wrap a command callback so the gate runs before it."""

    def gated(*args: Any, **kwargs: Any) -> Any:
        skip_reason = kwargs.pop(SKIP_OPTION_NAME, None)
        required = kwargs.pop("require_resolved_gate", False)
        if type(required) is not bool:
            raise DeployGateError("Invalid strict deploy selector")
        depth = _gate_depth.get()
        if _strict_invocation.get() is not None:
            raise DeployGateError("Strict deploy cannot invoke nested gated commands")
        strict = None
        if required:
            if (
                command_name != "deploy" or depth != 0 or skip_reason is not None
                or kwargs.get("dry_run") or not kwargs.get("config_file")
                or not kwargs.get("app_name") or kwargs.get("target") is not None
            ):
                raise DeployGateError("Strict deploy requires standalone -f and --app without bypasses")
            requested = Path(kwargs["config_file"]).expanduser().absolute()
            if not requested.is_file():
                raise DeployGateError("Strict deploy requires a configuration file")
            strict = _StrictInvocation(requested.parent.resolve() / requested.name, kwargs["app_name"])
        strict_token = _strict_invocation.set(strict)
        token = _gate_depth.set(depth + 1)
        override_token = _recorded_human_skip.set(False) if depth == 0 else None
        try:
            if depth == 0:
                result = run_gate(command_name, kwargs, skip_reason)
                if result == "recorded-human-skip":
                    _recorded_human_skip.set(True)
            if strict is not None and not strict.preflight_passed:
                raise DeployGateError("Strict deploy preflight did not run")
            result = callback(*args, **kwargs)
            if strict is not None:
                require_strict_resolved_gate(strict.resolved_plan)
            return result
        finally:
            if override_token is not None:
                _recorded_human_skip.reset(override_token)
            _gate_depth.reset(token)
            _strict_invocation.reset(strict_token)

    gated.__sbkube_deploy_gate__ = True  # type: ignore[attr-defined]
    gated.__wrapped__ = callback  # type: ignore[attr-defined]
    # Click has parsed and validated deploy's --deadline before its callback.
    # Scope the preflight gate and its callback with that same budget.
    return deploy_deadline_scope(gated) if command_name == "deploy" else gated


def install_gate(command: click.Command, *, operation_name: str | None = None) -> None:
    """Add ``--skip-deploy-gate`` and the gate wrapper to a mutating command."""
    if command.callback is None or getattr(
        command.callback, "__sbkube_deploy_gate__", False
    ):
        return
    command.params.append(
        click.Option(
            ["--skip-deploy-gate", SKIP_OPTION_NAME],
            metavar="REASON",
            default=None,
            help=(
                "Skip the deploy gate once (humans only, interactive terminal, reason "
                "recorded in the state DB)."
            ),
        )
    )
    if (operation_name or command.name) == "deploy":
        command.params.append(click.Option(
            ["--require-resolved-gate"], is_flag=True, default=False,
            help="Require enforce preflight and resolved gates for standalone -f FILE --app HELM.",
        ))
    command.callback = gate_callback(
        operation_name or command.name or "", command.callback
    )


def is_gated(command: click.Command) -> bool:
    return bool(getattr(command.callback, "__sbkube_deploy_gate__", False))
