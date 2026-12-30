"""``sbkube access issue``: mint a short-lived deployer token (human only)."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import click
from rich.markup import escape

from sbkube.commands.access import (
    DEFAULT_CONFIG_FILE,
    _expand,
    _require_access,
    console,
)
from sbkube.commands.access_client import api_route, wireguard_route
from sbkube.models.access_model import (
    MIN_TOKEN_TTL_SECONDS,
    AccessSettings,
    parse_go_duration_seconds,
)
from sbkube.utils.access_admin import NodeAdmin, cluster_ca
from sbkube.utils.access_checks import run_can_i
from sbkube.utils.access_issue import (
    LEGACY_DEPLOYER_USER,
    TOKEN_FILE_NAME,
    TokenIssueError,
    build_deployer_kubeconfig,
    check_token_dir,
    check_writable_parent,
    collision,
    deployer_user_name,
    dump_kubeconfig,
    ensure_private_dir,
    mint_token,
    overwrite_problem,
    protected_files,
    same_file,
    write_private_file,
)
from sbkube.utils.access_kubeconfig import (
    KubeconfigError,
    context_cluster,
    read_kubeconfig,
)
from sbkube.utils.access_profile import check_token
from sbkube.utils.datetime_utils import utc_now_aware
from sbkube.utils.deploy_gate import _is_interactive, require_human_terminal


def _validated_ttl(ttl: str) -> tuple[str, float]:
    try:
        seconds = parse_go_duration_seconds(ttl)
    except ValueError as e:
        raise click.UsageError(f"--ttl: {e}") from e
    if seconds < MIN_TOKEN_TTL_SECONDS:
        raise click.UsageError(
            f"--ttl {ttl!r} is below the 10m minimum (TokenRequest expirationSeconds >= 600)"
        )
    return ttl, seconds


def _verify_scope(
    access: AccessSettings,
    source: Path,
    context: str,
    config: Path,
    endpoint: tuple[str, str],
) -> None:
    scope = access.deployer.scope
    if scope is None:
        raise TokenIssueError("missing deployment scope")
    namespace = ("-n", scope.namespace)
    deployment = f"deployments.apps/{scope.deployment}"
    other_namespace = "default" if scope.namespace != "default" else "kube-system"
    checks = (
        (("get", deployment, *namespace), "yes"),
        (("patch", deployment, *namespace), "yes"),
        (("get", "deployments.apps", *namespace), "no"),
        (("patch", "deployments.apps", *namespace), "no"),
        (("create", "deployments.apps", *namespace), "no"),
        (("patch", deployment, "-A"), "no"),
        (("patch", deployment, "-n", other_namespace), "no"),
        (("delete", deployment, *namespace), "no"),
        (("get", "secrets", *namespace), "no"),
        (("create", "rolebindings.rbac.authorization.k8s.io", *namespace), "no"),
        (("create", "serviceaccounts", "--subresource=token", "-n", access.namespace), "no"),
        (("*", "*", "-A"), "no"),
    )
    route_args = ("--server", endpoint[0], "--tls-server-name", endpoint[1])
    for question, expected in checks:
        if wireguard_route(source, context) != endpoint:
            raise TokenIssueError(
                "WireGuard endpoint changed during scoped verification"
            )
        result = run_can_i(config, context, question, route_args=route_args)
        if result.answer != expected:
            raise TokenIssueError(f"scope check failed for {' '.join(question)}")


def _issue_scoped(
    access: AccessSettings,
    admin: Path,
    context: str,
    kubeconfig: dict,
    deployer_path: Path,
    token_path: Path,
    duration: str,
) -> None:
    """Validate a temporary credential before publishing either configured file."""
    endpoint = wireguard_route(admin, context)
    cluster = kubeconfig["clusters"][0]["cluster"]
    cluster.update({"server": endpoint[0], "tls-server-name": endpoint[1]})
    if token_path.is_symlink() or deployer_path.is_symlink():
        raise TokenIssueError("scoped credential paths cannot be symlinks")
    if token_path.exists() and not deployer_path.exists():
        raise TokenIssueError("existing scoped token has no matching kubeconfig")
    if deployer_path.exists() and read_kubeconfig(deployer_path) != kubeconfig:
        raise TokenIssueError("existing scoped kubeconfig targets a different route")
    ensure_private_dir(token_path.parent)
    token = mint_token(
        admin,
        context,
        access.namespace,
        access.deployer.service_account,
        duration,
        route_args=("--server", endpoint[0], "--tls-server-name", endpoint[1]),
    )
    subject = (
        f"system:serviceaccount:{access.namespace}:{access.deployer.service_account}"
    )
    check_token(token, subject, True, "issue", scoped=True)
    with TemporaryDirectory(dir=token_path.parent) as directory:
        probe = Path(directory) / "probe.yaml"
        staged_token = Path(directory) / TOKEN_FILE_NAME
        write_private_file(staged_token, token + "\n")
        kubeconfig["users"][0]["user"]["tokenFile"] = str(staged_token)
        write_private_file(probe, dump_kubeconfig(kubeconfig))
        _verify_scope(access, admin, context, probe, endpoint)
        check_token(token, subject, True, "issue", scoped=True)
    kubeconfig["users"][0]["user"]["tokenFile"] = str(token_path)
    write_private_file(deployer_path, dump_kubeconfig(kubeconfig))
    write_private_file(token_path, token + "\n")


@click.command(name="issue")
@click.option(
    "--via",
    type=click.Choice(["direct", "tunnel"]),
    help="권한 확인 경로. 제한형 발급은 WireGuard 터널만 사용합니다.",
)
@click.option(
    "--ttl",
    default=None,
    help="토큰 수명 (Go 형식, 최소 10m). 기본값은 settings.access.deployer.token_ttl.",
)
@click.option(
    "-f",
    "--file",
    "config_file",
    type=click.Path(path_type=Path, dir_okay=False),
    default=DEFAULT_CONFIG_FILE,
    show_default=True,
    help="sbkube.yaml 경로.",
)
@click.pass_context
def issue(
    ctx: click.Context, ttl: str | None, config_file: Path, via: str | None
) -> None:
    """배포용 ServiceAccount 토큰을 발급해 tokenFile과 deployer kubeconfig를 씁니다.

    사람이 터미널에서 실행합니다. 토큰은 출력하지 않고 mode 600 파일에만 둡니다.
    """
    require_human_terminal("sbkube access issue", _is_interactive)
    settings, access = _require_access(config_file)
    if access.readonly_only:
        raise click.ClickException(
            "readonly-only configuration cannot issue deployer credentials"
        )
    obj = ctx.obj or {}
    deployer = access.deployer
    if deployer.kubeconfig is None:
        raise click.ClickException(
            "settings.access.deployer.kubeconfig is not set; nowhere to write."
        )
    context = obj.get("context") or settings.kubeconfig_context
    if not context:
        raise click.ClickException(
            "no context: set settings.kubeconfig_context or pass --context."
        )
    admin_setting = obj.get("kubeconfig") or settings.kubeconfig
    node = NodeAdmin(access.admin) if access.admin.ssh_host else None
    if not admin_setting and node is None:
        raise click.ClickException(
            "no admin kubeconfig: set settings.kubeconfig or pass --kubeconfig."
        )
    duration, seconds = _validated_ttl(ttl if ttl is not None else deployer.token_ttl)

    if deployer.scope is not None:
        if (
            via == "direct"
            or seconds > 3600
            or not settings.kubeconfig
            or not settings.kubeconfig_context
            or context != settings.kubeconfig_context
            or not admin_setting
            or not same_file(_expand(admin_setting), _expand(settings.kubeconfig))
        ):
            raise click.ClickException(
                "scoped issuance requires the configured local issuer, tunnel and TTL <= 1h"
            )

    admin = _expand(admin_setting) if admin_setting else None
    deployer_path = _expand(deployer.kubeconfig).absolute()
    token_path = (_expand(access.token_dir) / TOKEN_FILE_NAME).absolute()
    readonly = (
        _expand(access.readonly.kubeconfig) if access.readonly.kubeconfig else None
    )
    if node is None and (admin is None or not admin.is_file()):
        raise click.ClickException(f"admin kubeconfig not found: {admin}")
    source = readonly if node is not None else admin
    if source is None or not source.is_file():
        raise click.ClickException(
            "node access requires an existing readonly kubeconfig"
        )
    try:
        protected = protected_files(admin, readonly)
    except KubeconfigError as e:
        raise click.ClickException(str(e)) from e
    for label, path in (
        ("deployer kubeconfig", deployer_path),
        ("token file", token_path),
    ):
        hit = collision(path, protected)
        if hit is not None:
            raise click.ClickException(f"{label} {path} must not be the {hit}.")
    if same_file(deployer_path, token_path):
        raise click.ClickException(
            "deployer kubeconfig and token file must be different files."
        )
    problem = overwrite_problem(
        deployer_path,
        token_path,
        deployer_user_name(context),
        (LEGACY_DEPLOYER_USER,),
    )
    if problem is not None:
        raise click.ClickException(problem)
    try:
        check_token_dir(token_path.parent)
        check_writable_parent(deployer_path)
    except TokenIssueError as e:
        raise click.ClickException(f"token not issued: {e}") from e
    try:
        kubeconfig = build_deployer_kubeconfig(
            read_kubeconfig(source), context, source, token_path
        )
        expected_ca = None
        if node is not None:
            _, cluster = context_cluster(read_kubeconfig(source), context, source)
            expected_ca = cluster_ca(cluster, source)
    except KubeconfigError as e:
        raise click.ClickException(str(e)) from e
    except TokenIssueError as e:
        raise click.ClickException(f"token not issued: {e}") from e

    if deployer.scope is not None:
        assert admin is not None
        try:
            _issue_scoped(
                access, admin, context, kubeconfig, deployer_path, token_path, duration
            )
        except (TokenIssueError, KubeconfigError, OSError) as exc:
            raise click.ClickException(f"scoped issuance failed: {exc}") from exc
        console.print(
            f"[green]verified scoped kubeconfig[/green] {escape(str(deployer_path))} (mode 600)"
        )
        return

    route_args: list[str] = []
    route = via or access.issue_via
    if route == "tunnel":
        cluster_name = kubeconfig["clusters"][0]["name"]
        route_args, _ = api_route(
            source, context, cluster_name.removesuffix("-tunnel"), route
        )

    try:
        if node is not None:
            assert expected_ca is not None
            node.verify(expected_ca)
            token = node.mint_token(
                access.namespace, deployer.service_account, duration
            )
        else:
            assert admin is not None
            token = mint_token(
                admin, context, access.namespace, deployer.service_account, duration
            )
        ensure_private_dir(token_path.parent)
        write_private_file(token_path, token + "\n")
        del token
    except TokenIssueError as e:
        raise click.ClickException(f"token not issued: {e}") from e
    try:
        write_private_file(deployer_path, dump_kubeconfig(kubeconfig))
    except TokenIssueError as e:
        raise click.ClickException(
            f"the token WAS written to {token_path}, but the deployer kubeconfig "
            f"was not: {e}"
        ) from e

    expires = utc_now_aware() + timedelta(seconds=seconds)
    console.print(f"[green]token file[/green]  {escape(str(token_path))} (mode 600)")
    console.print(f"[green]kubeconfig[/green]  {escape(str(deployer_path))} (mode 600)")
    console.print(
        f"expires    (requested; the API server may cap it) {expires.astimezone():%Y-%m-%d %H:%M:%S %Z} "
        f"({expires:%Y-%m-%d %H:%M:%S} UTC); renew with `sbkube access issue`."
    )

    result = run_can_i(
        deployer_path,
        context,
        ("create", "deployments.apps", "-A"),
        route_args=tuple(route_args),
    )
    console.print(
        f"can-i create deployments.apps -A: {escape(result.answer)} (route: {route})"
    )
    if result.answer != "yes":
        detail = f" ({escape(result.detail)})" if result.detail else ""
        console.print(
            f"[red]deployer check failed{detail}[/red]: the token was written, but "
            "either the deployer ServiceAccount lacks rights or the cluster is unreachable."
        )
        ctx.exit(1)
    console.print("[green]deployer credential works.[/green]")
