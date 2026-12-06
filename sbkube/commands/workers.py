"""Read-only commands for Cloudflare Workers deployment receipts."""

import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import click

from sbkube.utils.global_options import global_options
from sbkube.utils.output_formatter import OutputFormatter

MAX_RECEIPT_BYTES = 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
RELEASE_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
DEPLOYMENT_STATES = (
    "prepared",
    "failed_before_upload",
    "upload_outcome_unknown",
    "uploaded",
    "verification_failed",
    "http_verified",
    "skipped_docs_only",
)


class ReceiptError(ValueError):
    """Receipt content does not establish the requested identity."""


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for key, value in pairs:
        if key in data:
            raise ReceiptError("receipt contains duplicate fields")
        data[key] = value
    return data


def _load(path: Path, label: str) -> dict[str, Any]:
    try:
        if not path.is_file():
            raise ReceiptError(f"{label} receipt is missing or is not a regular file")
        with path.open("rb") as stream:
            payload = stream.read(MAX_RECEIPT_BYTES + 1)
        if len(payload) > MAX_RECEIPT_BYTES:
            raise ReceiptError(f"{label} receipt exceeds the size limit")
        data = json.loads(payload, object_pairs_hook=_unique_keys)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ReceiptError(f"{label} receipt is unreadable or invalid JSON") from None
    if not isinstance(data, dict):
        raise ReceiptError(f"{label} receipt must be a JSON object")
    return data


def _match(data: dict[str, Any], expected: dict[str, str], label: str) -> None:
    for field, value in expected.items():
        if data.get(field) != value:
            raise ReceiptError(f"{label} receipt {field} does not match")


def _receipt_result(
    deployment_path: Path,
    verification_path: Path,
    expected: dict[str, str],
) -> dict[str, Any]:
    deployment = _load(deployment_path, "deployment")
    state = deployment.get("status")
    if state not in DEPLOYMENT_STATES:
        raise ReceiptError("deployment receipt has an unsupported status")
    version = deployment.get("productVersion")
    if (
        not isinstance(version, str)
        or not RELEASE_VERSION.fullmatch(version)
        or version == "0.0.0"
    ):
        raise ReceiptError("deployment receipt has an invalid productVersion")
    sha_field = "sourceSha" if state == "skipped_docs_only" else "sha"
    identity = {
        "repositoryId": expected["repositoryId"],
        "productVersion": version,
        sha_field: expected["sha"],
    }
    _match(deployment, identity, "deployment")
    job_id = deployment.get("ciJobId")
    if job_id is not None:
        _match(deployment, {"ciJobId": expected["ciJobId"]}, "deployment")

    result: dict[str, Any] = {
        "schemaVersion": 1,
        "repositoryId": expected["repositoryId"],
        "sourceSha": expected["sha"],
        "productVersion": version,
        "deploymentStatus": state,
        "ciJobId": job_id,
        "status": "incomplete",
    }
    target = {key: expected[key] for key in ("domain", "workerName")}
    if state != "skipped_docs_only":
        _match(deployment, target, "deployment")
        result.update(target)
    if state not in {"http_verified", "skipped_docs_only"}:
        result["status"] = state
        return result

    verification = _load(verification_path, "verification")
    _match(verification, {"expectedSha": expected["sha"]}, "verification")
    if "ciJobId" in verification:
        _match(verification, {"ciJobId": expected["ciJobId"]}, "verification")
    if verification.get("status") == "failed":
        result["status"] = "verification_failed"
        return result
    _match(verification, identity, "verification")
    if state == "skipped_docs_only":
        last_sha = deployment.get("lastVerifiedSha")
        if not isinstance(last_sha, str) or not SHA.fullmatch(last_sha):
            raise ReceiptError("deployment receipt has an invalid lastVerifiedSha")
        _match(
            verification,
            {"status": "skipped_docs_only", "lastVerifiedSha": last_sha},
            "verification",
        )
        result["lastVerifiedSha"] = last_sha
        outcome = "skipped_docs_only"
    else:
        version_id = deployment.get("versionId")
        if not isinstance(version_id, str):
            raise ReceiptError("deployment receipt has an invalid Worker versionId")
        try:
            canonical_version = str(UUID(version_id))
        except ValueError:
            raise ReceiptError(
                "deployment receipt has an invalid Worker versionId"
            ) from None
        if canonical_version != version_id.lower():
            raise ReceiptError("deployment receipt has an invalid Worker versionId")
        _match(
            verification,
            {**target, "status": "verified", "versionId": version_id},
            "verification",
        )
        if not isinstance(deployment.get("http"), dict) or not deployment["http"]:
            raise ReceiptError("deployment receipt lacks HTTP verification")
        if (
            not isinstance(verification.get("browser"), dict)
            or not verification["browser"]
        ):
            raise ReceiptError("verification receipt lacks browser verification")
        result["workerVersionId"] = version_id
        outcome = "verified"
    result["status"] = outcome if job_id is not None else "job_unrecorded"
    return result


@click.group(name="workers")
def cmd() -> None:
    """Cloudflare Workers의 배포 증거를 읽습니다."""


@cmd.command(name="verify")
@global_options
@click.option(
    "--deployment", type=click.Path(dir_okay=False, path_type=Path), required=True
)
@click.option(
    "--verification", type=click.Path(dir_okay=False, path_type=Path), required=True
)
@click.option("--repository", required=True, help="예상 제품 저장소 ID.")
@click.option("--sha", required=True, help="예상 전체 소스 커밋 SHA.")
@click.option(
    "--job-id", type=click.IntRange(min=1), required=True, help="예상 GitLab 잡 ID."
)
@click.option("--domain", required=True, help="예상 운영 도메인.")
@click.option("--worker", required=True, help="예상 Cloudflare Worker 이름.")
@click.pass_context
def verify(
    ctx: click.Context,
    deployment: Path,
    verification: Path,
    repository: str,
    sha: str,
    job_id: int,
    domain: str,
    worker: str,
) -> None:
    """두 배포 영수증의 식별자와 검증 결과를 대조합니다."""
    if not SHA.fullmatch(sha):
        raise click.BadParameter(
            "expected a full lowercase Git SHA", param_hint="--sha"
        )
    expected = {
        "repositoryId": repository,
        "sha": sha,
        "ciJobId": str(job_id),
        "domain": domain,
        "workerName": worker,
    }
    try:
        result = _receipt_result(deployment, verification, expected)
    except ReceiptError as error:
        result = {"schemaVersion": 1, "status": "invalid", "error": str(error)}
    formatter = OutputFormatter(ctx.obj["format"])
    if formatter.format.value in {"json", "yaml"}:
        formatter.print_output(result)
    else:
        for key, value in result.items():
            if value is not None:
                click.echo(f"{key}: {value}")
    if result["status"] not in {"verified", "skipped_docs_only"}:
        ctx.exit(1)
