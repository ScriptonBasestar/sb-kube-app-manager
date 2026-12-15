"""Tests for the ``settings.access`` schema."""

import pytest

from sbkube.exceptions import ConfigValidationError
from sbkube.models.access_model import parse_go_duration_seconds
from sbkube.models.unified_config_model import UnifiedConfig, UnifiedSettings


def test_access_is_optional() -> None:
    assert UnifiedSettings().access is None


def test_readonly_and_deployer_cannot_share_service_account() -> None:
    with pytest.raises(ConfigValidationError, match="must be different"):
        UnifiedSettings(
            access={
                "readonly": {"service_account": "same"},
                "deployer": {"service_account": "same"},
            }
        )


@pytest.mark.parametrize("deployer", ["reader-view", "reader-cluster"])
def test_generated_clusterrolebinding_names_cannot_collide(deployer: str) -> None:
    with pytest.raises(ConfigValidationError, match="ClusterRoleBinding"):
        UnifiedSettings(
            access={
                "readonly": {"service_account": "reader"},
                "deployer": {"service_account": deployer},
            }
        )


def test_access_defaults() -> None:
    access = UnifiedSettings(access={}).access
    assert access is not None
    assert access.auto_profile is True
    assert access.issue_via == "direct"
    assert access.admin.ssh_host is None
    assert access.admin.expected_hostname is None
    assert access.namespace == "agent-access"
    assert access.token_dir == "~/.kube/agent-access"
    assert access.readonly.service_account == "agent-readonly"
    assert access.readonly.kubeconfig is None
    assert access.readonly.extra_rules == []
    assert access.deployer.service_account == "sbkube-deployer"
    assert access.deployer.kubeconfig is None
    assert access.deployer.token_ttl == "1h"


@pytest.mark.parametrize(
    "admin",
    [
        {"ssh_host": "node"},
        {"expected_hostname": "node"},
        {"ssh_host": "-oProxyCommand=evil", "expected_hostname": "node"},
        {"ssh_host": "node; id", "expected_hostname": "node"},
        {"ssh_host": "node", "expected_hostname": "$(id)"},
        {"ssh_host": "", "expected_hostname": "node"},
    ],
)
def test_node_admin_rejects_missing_identity_and_shell_syntax(admin: dict) -> None:
    with pytest.raises(ConfigValidationError):
        UnifiedSettings(access={"admin": admin})


def test_node_admin_schema() -> None:
    settings = UnifiedSettings(
        access={
            "admin": {
                "ssh_host": "operator@node-lan",
                "expected_hostname": "node1",
            }
        }
    )
    assert settings.access.admin.ssh_host == "operator@node-lan"
    schema = UnifiedSettings.model_json_schema()
    assert "AccessAdminSettings" in schema["$defs"]


def test_extra_rules_accept_rbac_field_names() -> None:
    access = UnifiedSettings(
        access={
            "readonly": {
                "extra_rules": [
                    {
                        "apiGroups": ["cert-manager.io"],
                        "resources": ["certificates"],
                        "verbs": ["get", "list"],
                        "resourceNames": ["web"],
                    }
                ]
            }
        }
    ).access
    assert access is not None
    rule = access.readonly.extra_rules[0]
    assert rule.api_groups == ["cert-manager.io"]
    assert rule.resource_names == ["web"]
    assert rule.non_resource_urls == []


@pytest.mark.parametrize("ttl", ["10m", "30m", "1h", "1h30m", "600s", "1.5h"])
def test_token_ttl_accepts_go_durations(ttl: str) -> None:
    settings = UnifiedSettings(access={"deployer": {"token_ttl": ttl}})
    assert settings.access is not None
    assert settings.access.deployer.token_ttl == ttl


@pytest.mark.parametrize(
    "ttl",
    [
        "",
        "0",
        "0m",
        "0h0m",
        "1d",
        "abc",
        "-1h",
        "1h 30m",
        "30",
        "9m",
        "90s",
        "599s",
        "1h1h",
        "30m30m",
        "30m1h",
        "1s1s",
    ],
)
def test_token_ttl_rejects_bad_values(ttl: str) -> None:
    with pytest.raises(ConfigValidationError, match="token_ttl"):
        UnifiedSettings(access={"deployer": {"token_ttl": ttl}})


def test_parse_go_duration_seconds() -> None:
    assert parse_go_duration_seconds("1h30m") == 5400
    assert parse_go_duration_seconds("90s") == 90


def test_empty_verbs_rejected() -> None:
    with pytest.raises(ConfigValidationError, match="verbs"):
        UnifiedSettings(
            access={"readonly": {"extra_rules": [{"resources": ["pods"], "verbs": []}]}}
        )


def test_missing_verbs_rejected() -> None:
    with pytest.raises(ConfigValidationError, match="verbs"):
        UnifiedSettings(access={"readonly": {"extra_rules": [{"resources": ["pods"]}]}})


@pytest.mark.parametrize(
    "access",
    [
        {"bogus": 1},
        {"readonly": {"bogus": 1}},
        {"deployer": {"bogus": 1}},
        {"readonly": {"extra_rules": [{"verbs": ["get"], "bogus": 1}]}},
    ],
)
def test_extra_field_rejected(access: dict) -> None:
    with pytest.raises(ConfigValidationError, match="bogus"):
        UnifiedSettings(access=access)


@pytest.mark.parametrize("route", ["direct", "tunnel"])
def test_access_in_unified_config_and_not_inherited_by_phases(route: str) -> None:
    config = UnifiedConfig(
        **{
            "apiVersion": "sbkube/v1",
            "settings": {"access": {"namespace": "root-ns", "issue_via": route}},
            "phases": {
                "p1": {
                    "apps": {"a": {"type": "exec", "commands": ["true"]}},
                }
            },
        }
    )
    assert config.settings.access is not None
    assert config.settings.access.namespace == "root-ns"
    assert config.settings.access.issue_via == route
    # Phase settings are independent models: access stays unset unless declared.
    assert config.phases["p1"].settings is None


@pytest.mark.parametrize("route", ["auto", "", None])
def test_invalid_issue_route_is_not_silently_replaced_by_direct(route: str | None) -> None:
    with pytest.raises(ConfigValidationError, match="issue_via"):
        UnifiedSettings(access={"issue_via": route})


def test_ttl_minimum_message_names_the_limit() -> None:
    with pytest.raises(ConfigValidationError, match="10m minimum"):
        UnifiedSettings(access={"deployer": {"token_ttl": "9m"}})


@pytest.mark.parametrize(
    "rule",
    [
        {"verbs": ["get"]},
        {"verbs": ["get"], "resources": ["pods"], "nonResourceURLs": ["/healthz"]},
        {"verbs": [""], "resources": ["pods"]},
        {"verbs": ["get"], "resources": [""]},
        {"verbs": ["get"], "resources": ["pods"], "resourceNames": [" "]},
        {"verbs": ["get"], "nonResourceURLs": [""]},
    ],
)
def test_policy_rule_rejects_invalid_shapes(rule: dict) -> None:
    with pytest.raises(ConfigValidationError):
        UnifiedSettings(access={"readonly": {"extra_rules": [rule]}})


@pytest.mark.parametrize(
    "rule",
    [
        {"verbs": ["get"], "resources": ["pods"]},
        {"verbs": ["get"], "nonResourceURLs": ["/healthz"]},
    ],
)
def test_policy_rule_accepts_one_target_kind(rule: dict) -> None:
    settings = UnifiedSettings(access={"readonly": {"extra_rules": [rule]}})
    assert settings.access is not None
    assert len(settings.access.readonly.extra_rules) == 1


@pytest.mark.parametrize("bad", ["", "-A", "Agent", "a_b", "-x", "x-", "a" * 64, "a b"])
@pytest.mark.parametrize(
    "block",
    [
        lambda v: {"namespace": v},
        lambda v: {"readonly": {"service_account": v}},
        lambda v: {"deployer": {"service_account": v}},
    ],
)
def test_names_must_be_dns_labels(bad: str, block) -> None:
    with pytest.raises(ConfigValidationError, match="DNS-1123"):
        UnifiedSettings(access=block(bad))


def test_names_accept_dns_labels() -> None:
    settings = UnifiedSettings(
        access={
            "namespace": "a" * 63,
            "readonly": {"service_account": "agent-ro1"},
            "deployer": {"service_account": "x"},
        }
    )
    assert settings.access is not None
    assert settings.access.namespace == "a" * 63
