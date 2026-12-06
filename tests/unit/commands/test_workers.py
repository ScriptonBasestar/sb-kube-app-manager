"""Contract tests for the read-only Workers receipt command."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from sbkube.cli import main

SHA = "a" * 40
OLD_SHA = "b" * 40
VERSION_ID = "77c831ec-0dfe-4a06-a1bd-eb9d216736e6"
IDENTITY = {"repositoryId": "simpleweb-qrcove", "productVersion": "0.19.2"}
TARGET = {"domain": "qrcove.cc", "workerName": "qrcove"}
ORIGIN = "https://qrcove.cc"


def invoke(
    tmp_path: Path, deployment: dict, verification: dict | None
) -> tuple[Result, dict]:
    deployment_path = tmp_path / "ci-deployment.json"
    verification_path = tmp_path / "ci-verification.json"
    deployment_path.write_text(json.dumps(deployment))
    if verification is not None:
        verification_path.write_text(json.dumps(verification))
    result = CliRunner().invoke(
        main,
        [
            "--format",
            "json",
            "workers",
            "verify",
            "--deployment",
            str(deployment_path),
            "--verification",
            str(verification_path),
            "--repository",
            IDENTITY["repositoryId"],
            "--sha",
            SHA,
            "--job-id",
            "41",
            "--domain",
            TARGET["domain"],
            "--worker",
            TARGET["workerName"],
        ],
    )
    return result, json.loads(result.output)


@pytest.fixture
def receipts() -> tuple[dict, dict]:
    common = {**IDENTITY, **TARGET, "sha": SHA, "versionId": VERSION_ID}
    return (
        {
            **common,
            "status": "http_verified",
            "ciJobId": "41",
            "http": {"paths": 5, "origin": ORIGIN},
        },
        {
            **common,
            "status": "verified",
            "expectedSha": SHA,
            "browser": {
                "engine": "chromium",
                "pages": [
                    {
                        "path": "/",
                        "settledPath": "/",
                        "status": 200,
                        "canonical": ORIGIN + "/",
                        "noindex": False,
                    },
                    {
                        "path": "/ci-browser-not-found-fixture/",
                        "settledPath": "/ci-browser-not-found-fixture/",
                        "status": 404,
                        "canonical": None,
                        "noindex": True,
                    },
                ],
            },
        },
    )


def test_matches_existing_receipt_pair(
    tmp_path: Path, receipts: tuple[dict, dict]
) -> None:
    result, evidence = invoke(tmp_path, *receipts)
    assert result.exit_code == 0, result.output
    assert evidence["status"] == "verified"
    assert evidence["workerVersionId"] == VERSION_ID
    assert evidence["ciJobId"] == "41"


@pytest.mark.parametrize("field", ["sha", "workerName", "versionId", "productVersion"])
def test_rejects_mismatched_verification(
    tmp_path: Path, receipts: tuple[dict, dict], field: str
) -> None:
    deployment, verification = receipts
    verification[field] = "unexpected"
    result, evidence = invoke(tmp_path, deployment, verification)
    assert result.exit_code == 1
    assert evidence["status"] == "invalid"
    assert field in evidence["error"]
    assert "unexpected" not in result.output


def test_reports_outcome_unknown_without_a_verification_file(
    tmp_path: Path, receipts: tuple[dict, dict]
) -> None:
    deployment, _ = receipts
    deployment["status"] = "upload_outcome_unknown"
    result, evidence = invoke(tmp_path, deployment, None)
    assert result.exit_code == 1
    assert evidence["status"] == "upload_outcome_unknown"


def test_preserves_historical_receipts_without_claiming_job_binding(
    tmp_path: Path, receipts: tuple[dict, dict]
) -> None:
    deployment, verification = receipts
    del deployment["ciJobId"]
    result, evidence = invoke(tmp_path, deployment, verification)
    assert result.exit_code == 1
    assert evidence["status"] == "job_unrecorded"
    assert evidence["workerVersionId"] == VERSION_ID


def test_requires_job_id_and_browser_evidence(
    tmp_path: Path, receipts: tuple[dict, dict]
) -> None:
    deployment, verification = receipts
    result, evidence = invoke(tmp_path, deployment, None)
    assert result.exit_code == 1
    assert evidence["status"] == "invalid"
    result, evidence = invoke(tmp_path, {**deployment, "ciJobId": "42"}, verification)
    assert result.exit_code == 1
    assert "ciJobId" in evidence["error"]
    del verification["browser"]
    result, evidence = invoke(tmp_path, deployment, verification)
    assert result.exit_code == 1
    assert "browser verification" in evidence["error"]


def test_rejects_foreign_http_and_empty_browser_results(
    tmp_path: Path, receipts: tuple[dict, dict]
) -> None:
    deployment, verification = receipts
    result, evidence = invoke(
        tmp_path,
        {**deployment, "http": {"paths": 5, "origin": "https://example.invalid"}},
        verification,
    )
    assert result.exit_code == 1
    assert "HTTP verification" in evidence["error"]
    verification["browser"]["pages"] = []
    result, evidence = invoke(tmp_path, deployment, verification)
    assert result.exit_code == 1
    assert "browser home or 404" in evidence["error"]


def test_docs_only_preserves_prior_sha_without_claiming_target_match(
    tmp_path: Path,
) -> None:
    common = {
        **IDENTITY,
        "status": "skipped_docs_only",
        "sourceSha": SHA,
        "lastVerifiedSha": OLD_SHA,
    }
    result, evidence = invoke(
        tmp_path, {**common, "ciJobId": "41"}, {**common, "expectedSha": SHA}
    )
    assert result.exit_code == 1
    assert evidence["deploymentStatus"] == "skipped_docs_only"
    assert evidence["status"] == "skip_target_unrecorded"
    assert evidence["lastVerifiedSha"] == OLD_SHA
    assert "workerVersionId" not in evidence
