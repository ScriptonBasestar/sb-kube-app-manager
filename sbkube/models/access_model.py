"""Access settings model (``settings.access``) for ``sbkube access``.

Agents run sbkube with the same OS uid as the human, so the only boundary they
cannot bypass is Kubernetes RBAC: agents get a readonly ServiceAccount
kubeconfig, and deploys use a short-lived token a human issues.

Only the global (root) ``settings`` carries ``access``. It is not part of the
settings that flow to phases or apps (see ``utils/settings_inheritance.py``), so
a phase/app-level ``access`` block validates but is never read.
"""

import re
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from .base_model import ConfigBaseModel

# Units come in h, m, s order, each at most once (``1h1h`` is rejected).
_GO_DURATION = re.compile(
    r"(?=.)(?:\d+(?:\.\d+)?h)?(?:\d+(?:\.\d+)?m)?(?:\d+(?:\.\d+)?s)?"
)
_GO_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([hms])")
_GO_DURATION_SECONDS = {"h": 3600, "m": 60, "s": 1}
# TokenRequest rejects expirationSeconds below 10 minutes.
MIN_TOKEN_TTL_SECONDS = 600


_DNS_LABEL = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?")


def validate_dns_label(value: str, field: str) -> str:
    """Names passed to kubectl must be DNS-1123 labels (rejects "", "-A", uppercase)."""
    if not _DNS_LABEL.fullmatch(value):
        msg = (
            f"{field} {value!r} is not a DNS-1123 label: lowercase letters, digits "
            "and - only, starting and ending alphanumeric, at most 63 characters"
        )
        raise ValueError(msg)
    return value


def parse_go_duration_seconds(value: str) -> float:
    """Parse a Go-style duration (``30m``, ``1h``, ``1h30m``) into seconds.

    Each unit may appear once, in h, m, s order.

    Raises:
        ValueError: If the text is not a duration or is not greater than zero.

    """
    if not _GO_DURATION.fullmatch(value):
        msg = (
            f"invalid duration {value!r}: use Go-style units in h, m, s order "
            "such as 30m, 1h, 1h30m"
        )
        raise ValueError(msg)
    total = sum(
        float(amount) * _GO_DURATION_SECONDS[unit]
        for amount, unit in _GO_DURATION_PART.findall(value)
    )
    if total <= 0:
        msg = f"invalid duration {value!r}: must be greater than zero"
        raise ValueError(msg)
    return total


class AccessPolicyRule(ConfigBaseModel):
    """Extra read rule for the readonly ServiceAccount (RBAC PolicyRule shape)."""

    model_config = ConfigDict(populate_by_name=True)

    api_groups: Annotated[
        list[str],
        Field(
            alias="apiGroups",
            description='API groups of the rule ("" is the core group)',
        ),
    ] = []

    resources: Annotated[
        list[str],
        Field(
            description="Resources the rule applies to",
        ),
    ] = []

    verbs: Annotated[
        list[str],
        Field(
            min_length=1,
            description="Allowed verbs (at least one)",
        ),
    ]

    resource_names: Annotated[
        list[str],
        Field(
            alias="resourceNames",
            description="Restrict the rule to these resource names",
        ),
    ] = []

    non_resource_urls: Annotated[
        list[str],
        Field(
            alias="nonResourceURLs",
            description="Non-resource URL paths the rule applies to",
        ),
    ] = []

    @field_validator("verbs", "resources", "resource_names", "non_resource_urls")
    @classmethod
    def reject_empty_entries(cls, v: list[str]) -> list[str]:
        """An empty string never matches anything; refuse it instead of ignoring."""
        if any(not item.strip() for item in v):
            msg = "entries must be non-empty strings"
            raise ValueError(msg)
        return v

    @model_validator(mode="after")
    def require_one_target(self) -> "AccessPolicyRule":
        """RBAC rules target resources or nonResourceURLs, never both or neither."""
        if bool(self.resources) == bool(self.non_resource_urls):
            msg = "exactly one of resources / nonResourceURLs is required"
            raise ValueError(msg)
        return self


class AccessReadonlySettings(ConfigBaseModel):
    """Readonly (agent) credential: ServiceAccount and generated kubeconfig."""

    service_account: Annotated[
        str,
        Field(
            description="ServiceAccount used by agents",
        ),
    ] = "agent-readonly"

    @field_validator("service_account")
    @classmethod
    def validate_service_account(cls, v: str) -> str:
        return validate_dns_label(v, "service_account")

    kubeconfig: Annotated[
        str | None,
        Field(
            description="Path of the agent kubeconfig",
        ),
    ] = None

    extra_rules: Annotated[
        list[AccessPolicyRule],
        Field(
            description="Cluster-specific extra read rules",
        ),
    ] = []


class DeploymentScope(ConfigBaseModel):
    """A single named Deployment in an existing namespace."""

    namespace: str
    deployment: str

    @field_validator("namespace", "deployment")
    @classmethod
    def validate_target(cls, value: str) -> str:
        return validate_dns_label(value, "deployment scope")


class AccessDeployerSettings(ConfigBaseModel):
    """Deployer credential: ServiceAccount and short-lived token."""

    service_account: Annotated[
        str,
        Field(
            description="ServiceAccount that deploys",
        ),
    ] = "sbkube-deployer"

    @field_validator("service_account")
    @classmethod
    def validate_service_account(cls, v: str) -> str:
        return validate_dns_label(v, "service_account")

    kubeconfig: Annotated[
        str | None,
        Field(
            description="Path of the deployer kubeconfig",
        ),
    ] = None

    token_ttl: Annotated[
        str,
        Field(
            description="Lifetime of an issued token (Go-style duration, e.g. 30m, 1h, 1h30m)",
        ),
    ] = "1h"

    scope: DeploymentScope | None = Field(
        default=None, description="Limit access to get and patch on one named Deployment"
    )

    @model_validator(mode="after")
    def require_scoped_identity(self) -> "AccessDeployerSettings":
        if self.scope is not None:
            if self.service_account == "sbkube-deployer" or not self.kubeconfig:
                raise ValueError("scoped access requires a dedicated ServiceAccount and kubeconfig")
            if parse_go_duration_seconds(self.token_ttl) > 3600:
                raise ValueError("scoped token_ttl cannot exceed 1h")
        return self

    @field_validator("token_ttl")
    @classmethod
    def validate_token_ttl(cls, v: str) -> str:
        """Reject anything but a Go-style duration of at least 10 minutes."""
        if parse_go_duration_seconds(v) < MIN_TOKEN_TTL_SECONDS:
            msg = (
                f"token_ttl {v!r} is below the 10m minimum "
                "(TokenRequest expirationSeconds >= 600)"
            )
            raise ValueError(msg)
        return v


class AccessAdminSettings(ConfigBaseModel):
    """Optional node-only administrator transport; unset keeps local kubectl."""

    ssh_host: str | None = Field(
        default=None, description="SSH destination (alias or user@host) of a k3s server"
    )
    expected_hostname: str | None = Field(
        default=None, description="Exact hostname returned by the selected k3s server"
    )

    @field_validator("ssh_host", "expected_hostname")
    @classmethod
    def validate_destination(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(
            r"[a-zA-Z0-9_][a-zA-Z0-9_.@:-]*", value
        ):
            raise ValueError(
                "use a hostname or SSH alias, without options or shell syntax"
            )
        return value

    @model_validator(mode="after")
    def require_identity(self) -> "AccessAdminSettings":
        if bool(self.ssh_host) != bool(self.expected_hostname):
            raise ValueError(
                "ssh_host and expected_hostname must be configured together"
            )
        return self


class AccessSettings(ConfigBaseModel):
    """Agent access boundary (``settings.access``).

    Examples:
        settings:
          kubeconfig: ~/.kube/admin          # admin credential
          kubeconfig_context: prod
          access:
            namespace: agent-access
            readonly:
              kubeconfig: ~/.kube/prod-agent
            deployer:
              token_ttl: 1h

    """

    readonly_only: bool = Field(
        default=False, description="Never provision or issue deployer credentials"
    )

    issue_via: Literal["direct", "tunnel"] = Field(
        default="direct",
        description="API route for permission checks and scoped token issuance",
    )

    auto_profile: Annotated[
        bool,
        Field(
            description="Pick readonly/deployer kubeconfig per command; fail closed on unavailable credentials",
        ),
    ] = True

    admin: AccessAdminSettings = Field(
        default_factory=AccessAdminSettings,
        description="Node-only admin transport (SSH to sudo -n k3s kubectl)",
    )

    namespace: Annotated[
        str,
        Field(
            description="Namespace holding the access ServiceAccounts",
        ),
    ] = "agent-access"

    @field_validator("namespace")
    @classmethod
    def validate_namespace(cls, v: str) -> str:
        return validate_dns_label(v, "namespace")

    token_dir: Annotated[
        str,
        Field(
            description="Directory for token files (mode 600)",
        ),
    ] = "~/.kube/agent-access"

    readonly: Annotated[
        AccessReadonlySettings,
        Field(
            default_factory=AccessReadonlySettings,
            description="Readonly agent credential",
        ),
    ]

    deployer: Annotated[
        AccessDeployerSettings,
        Field(
            default_factory=AccessDeployerSettings,
            description="Deployer credential",
        ),
    ]

    @model_validator(mode="after")
    def require_distinct_service_accounts(self) -> "AccessSettings":
        if self.deployer.scope is not None:
            if self.readonly_only or self.admin.ssh_host or self.issue_via != "tunnel":
                raise ValueError("scoped access requires a local issuer and tunnel routing")
            if not self.auto_profile:
                raise ValueError("scoped access requires auto_profile")
            if self.token_dir == "~/.kube/agent-access":
                raise ValueError("scoped access requires a dedicated token_dir")
        if self.readonly.service_account == self.deployer.service_account:
            raise ValueError("readonly and deployer service_account must be different")
        if self.deployer.service_account in {
            f"{self.readonly.service_account}-view",
            f"{self.readonly.service_account}-cluster",
        }:
            raise ValueError(
                "deployer service_account collides with a generated readonly ClusterRoleBinding"
            )
        return self
