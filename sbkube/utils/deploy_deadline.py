"""Scoped cooperative deadline for deploy subprocesses and stage boundaries."""

import subprocess
import time
from contextvars import ContextVar
from functools import wraps
from typing import Any

import click

_deadline: ContextVar[float | None] = ContextVar("sbkube_deploy_deadline", default=None)


class DeployDeadlineExceeded(click.ClickException):
    """The deployment may have changed the target before its budget expired."""

    def __init__(self) -> None:
        super().__init__("Deploy deadline expired; remote outcome may be uncertain")


def check_deploy_deadline() -> None:
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() >= deadline:
        raise DeployDeadlineExceeded()


def deploy_deadline_scope(callback):
    """Bind one deadline to a synchronous Click invocation and always reset it."""
    @wraps(callback)
    def wrapped(*args, **kwargs):
        seconds = kwargs.get("deadline")
        current = _deadline.get()
        requested = time.monotonic() + seconds if seconds is not None else None
        if current is not None and requested is not None:
            effective = min(current, requested)
        else:
            effective = current if current is not None else requested
        # The outer deploy gate may already hold this exact deadline. Reuse
        # that scope without resetting or extending it in the command body.
        if current is not None and effective == current:
            check_deploy_deadline()
            result = callback(*args, **kwargs)
            check_deploy_deadline()
            return result
        token = _deadline.set(effective)
        try:
            check_deploy_deadline()
            result = callback(*args, **kwargs)
            check_deploy_deadline()
            return result
        finally:
            _deadline.reset(token)

    return wrapped


def budgeted_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
    """Limit each directly supervised child to the shorter existing timeout."""
    deadline = _deadline.get()
    if deadline is None:
        return subprocess.run(*args, **kwargs)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DeployDeadlineExceeded()
    timeout = kwargs.get("timeout")
    limited = timeout is None or remaining < timeout
    if limited:
        kwargs["timeout"] = remaining
    try:
        result = subprocess.run(*args, **kwargs)
    except subprocess.TimeoutExpired as error:
        if limited:
            raise DeployDeadlineExceeded() from error
        raise
    check_deploy_deadline()
    return result
