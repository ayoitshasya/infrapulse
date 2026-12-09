import json

import pytest
from botocore.exceptions import ClientError
from typer.testing import CliRunner

from opsctl import cli
from opsctl.clients import make_s3_client
from opsctl.config import Settings
from opsctl.errors import OpsctlError
from opsctl.s3_audit import audit_bucket
from tests.aws_helpers import make_bucket, s3_client

runner = CliRunner()
BUCKET = "infrapulse-backups-audit"
ALL_CHECKS = {
    "versioning",
    "encryption",
    "public_access_block",
    "lifecycle_expiry",
    "https_only_policy",
}


def tls_policy(bucket: str = BUCKET, **overrides: object) -> dict:
    statement = {
        "Sid": "DenyInsecureTransport",
        "Effect": "Deny",
        "Principal": "*",
        "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
    }
    statement.update(overrides)
    return {"Version": "2012-10-17", "Statement": [statement]}


def configure(
    *,
    versioning: str | None = "Enabled",
    encryption: bool = True,
    public_access: dict | None = None,
    lifecycle: list | None = ...,
    policy: dict | None = ...,
) -> None:
    """Create the bucket the way terraform/s3.tf does, with optional gaps."""
    make_bucket(BUCKET)
    s3 = s3_client()
    if versioning:
        s3.put_bucket_versioning(
            Bucket=BUCKET, VersioningConfiguration={"Status": versioning}
        )
    if encryption:
        s3.put_bucket_encryption(
            Bucket=BUCKET,
            ServerSideEncryptionConfiguration={
                "Rules": [
                    {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
                ]
            },
        )
    block = {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    }
    if public_access is not False:
        block.update(public_access or {})
        s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration=block)
    if lifecycle is ...:
        lifecycle = [
            {
                "ID": "expire-old-backups",
                "Status": "Enabled",
                "Filter": {},
                "Expiration": {"Days": 30},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
            }
        ]
    if lifecycle:
        s3.put_bucket_lifecycle_configuration(
            Bucket=BUCKET, LifecycleConfiguration={"Rules": lifecycle}
        )
    if policy is ...:
        policy = tls_policy()
    if policy:
        s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(policy))


def run_audit() -> dict[str, tuple[bool, str]]:
    checks = audit_bucket(make_s3_client(Settings()), BUCKET)
    return {c.name: (c.ok, c.detail) for c in checks}


def failing(results: dict[str, tuple[bool, str]]) -> set[str]:
    return {name for name, (ok, _) in results.items() if not ok}


@pytest.mark.usefixtures("aws")
def test_compliant_bucket_passes_every_check() -> None:
    configure()
    results = run_audit()
    assert set(results) == ALL_CHECKS
    assert failing(results) == set()
    assert "after 30 days" in results["lifecycle_expiry"][1]


@pytest.mark.usefixtures("aws")
@pytest.mark.parametrize(
    ("gap", "expected_failure"),
    [
        ({"versioning": None}, "versioning"),
        ({"versioning": "Suspended"}, "versioning"),
        ({"encryption": False}, "encryption"),
        ({"public_access": False}, "public_access_block"),
        ({"public_access": {"BlockPublicPolicy": False}}, "public_access_block"),
        ({"lifecycle": None}, "lifecycle_expiry"),
        ({"policy": None}, "https_only_policy"),
    ],
)
def test_each_gap_fails_exactly_its_own_check(gap: dict, expected_failure: str) -> None:
    configure(**gap)
    assert failing(run_audit()) == {expected_failure}


@pytest.mark.usefixtures("aws")
def test_public_access_detail_names_the_missing_setting() -> None:
    configure(public_access={"RestrictPublicBuckets": False})
    assert "RestrictPublicBuckets" in run_audit()["public_access_block"][1]


@pytest.mark.usefixtures("aws")
@pytest.mark.parametrize(
    "rule",
    [
        # only cleans up multipart uploads, never expires objects
        {
            "ID": "abort-only",
            "Status": "Enabled",
            "Filter": {},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
        },
        # expiry rule that is switched off
        {
            "ID": "disabled",
            "Status": "Disabled",
            "Filter": {},
            "Expiration": {"Days": 30},
        },
    ],
)
def test_lifecycle_needs_an_enabled_expiry_rule(rule: dict) -> None:
    configure(lifecycle=[rule])
    assert failing(run_audit()) == {"lifecycle_expiry"}


@pytest.mark.usefixtures("aws")
@pytest.mark.parametrize(
    "override",
    [
        {"Effect": "Allow"},
        {"Condition": {"Bool": {"aws:SecureTransport": "true"}}},
        {"Condition": {}},
        {"Principal": {"AWS": "arn:aws:iam::123456789012:root"}},
        {"Action": "s3:GetObject"},
        {"Resource": ["arn:aws:s3:::infrapulse-backups-audit"]},  # objects not covered
    ],
)
def test_https_policy_must_really_deny_plain_http(override: dict) -> None:
    configure(policy=tls_policy(**override))
    assert failing(run_audit()) == {"https_only_policy"}


@pytest.mark.usefixtures("aws")
def test_https_policy_accepts_wildcard_resource_and_aws_principal_form() -> None:
    configure(policy=tls_policy(Resource="*", Principal={"AWS": "*"}, Action=["s3:*"]))
    assert failing(run_audit()) == set()


@pytest.mark.usefixtures("aws")
def test_unreadable_setting_fails_that_check_but_audit_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure()
    client = make_s3_client(Settings())

    def denied(**_: object) -> None:
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "Op")

    monkeypatch.setattr(client, "get_bucket_encryption", denied)
    checks = {c.name: c for c in audit_bucket(client, BUCKET)}
    assert not checks["encryption"].ok
    assert "AccessDenied" in checks["encryption"].detail
    assert checks["versioning"].ok  # the others still ran


@pytest.mark.usefixtures("aws")
def test_missing_bucket_raises() -> None:
    with pytest.raises(OpsctlError):
        audit_bucket(make_s3_client(Settings()), "bucket-that-does-not-exist")


# ---- CLI ---------------------------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_cli_audit_pass_exit_0(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSCTL_BUCKET", BUCKET)
    configure()
    result = runner.invoke(cli.app, ["s3", "audit"])
    assert result.exit_code == 0, result.output
    assert result.output.count("PASS") == 5
    assert "all checks passed" in result.output


@pytest.mark.usefixtures("aws")
def test_cli_audit_fail_exit_1_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSCTL_BUCKET", BUCKET)
    configure(versioning=None, policy=None)
    result = runner.invoke(cli.app, ["s3", "audit", "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["ok"] is False
    assert {c["name"] for c in data["checks"] if not c["ok"]} == {
        "versioning",
        "https_only_policy",
    }


@pytest.mark.usefixtures("aws")
def test_cli_audit_unknown_bucket_exit_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSCTL_BUCKET", "bucket-that-does-not-exist")
    result = runner.invoke(cli.app, ["s3", "audit"])
    assert result.exit_code == 1
    assert "error:" in result.output


def test_cli_audit_without_bucket_setting_exit_2() -> None:
    result = runner.invoke(cli.app, ["s3", "audit"])
    assert result.exit_code == 2
