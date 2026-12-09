"""`opsctl s3 audit`: does the backup bucket have the protections Terraform sets?

Checks: versioning, default encryption, the four public access block settings,
a lifecycle expiry rule, and a policy that denies non-HTTPS requests.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from opsctl.awserrors import aws_errors
from opsctl.output import render_table

_PUBLIC_ACCESS_SETTINGS = (
    "BlockPublicAcls",
    "IgnorePublicAcls",
    "BlockPublicPolicy",
    "RestrictPublicBuckets",
)


@dataclass(frozen=True)
class AuditCheck:
    name: str
    ok: bool
    detail: str


def _read(call: Callable[[], Any], missing_code: str) -> tuple[Any, str | None]:
    """Run one AWS read. Returns (value, None) or (None, reason it is unavailable).

    `missing_code` is the error AWS uses for "this setting was never configured".
    Any other failure (for example AccessDenied) is reported as unreadable, so the
    audit never claims a setting is fine when it could not look.
    """
    try:
        return call(), None
    except ClientError as err:
        code = err.response.get("Error", {}).get("Code", "Unknown")
        if code == missing_code:
            return None, "not configured"
        return None, f"could not read ({code})"
    except BotoCoreError as err:
        return None, f"could not read ({type(err).__name__})"


def check_versioning(s3: Any, bucket: str) -> AuditCheck:
    value, problem = _read(lambda: s3.get_bucket_versioning(Bucket=bucket), "")
    if problem:
        return AuditCheck("versioning", False, problem)
    status = value.get("Status", "Disabled")
    return AuditCheck("versioning", status == "Enabled", f"status {status}")


def check_encryption(s3: Any, bucket: str) -> AuditCheck:
    value, problem = _read(
        lambda: s3.get_bucket_encryption(Bucket=bucket),
        "ServerSideEncryptionConfigurationNotFoundError",
    )
    if problem:
        return AuditCheck("encryption", False, problem)
    rules = value.get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
    algorithms = [
        r.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm")
        for r in rules
    ]
    ok = any(a in ("AES256", "aws:kms", "aws:kms:dsse") for a in algorithms)
    return AuditCheck("encryption", ok, f"default algorithm {algorithms or 'none'}")


def check_public_access_block(s3: Any, bucket: str) -> AuditCheck:
    value, problem = _read(
        lambda: s3.get_public_access_block(Bucket=bucket),
        "NoSuchPublicAccessBlockConfiguration",
    )
    if problem:
        return AuditCheck("public_access_block", False, problem)
    config = value.get("PublicAccessBlockConfiguration", {})
    off = [name for name in _PUBLIC_ACCESS_SETTINGS if config.get(name) is not True]
    if off:
        return AuditCheck(
            "public_access_block", False, "not enabled: " + ", ".join(off)
        )
    return AuditCheck("public_access_block", True, "all 4 settings enabled")


def check_lifecycle(s3: Any, bucket: str) -> AuditCheck:
    value, problem = _read(
        lambda: s3.get_bucket_lifecycle_configuration(Bucket=bucket),
        "NoSuchLifecycleConfiguration",
    )
    if problem:
        return AuditCheck("lifecycle_expiry", False, problem)
    for rule in value.get("Rules", []):
        expiration = rule.get("Expiration", {})
        if rule.get("Status") == "Enabled" and (
            "Days" in expiration or "Date" in expiration
        ):
            days = expiration.get("Days")
            return AuditCheck(
                "lifecycle_expiry",
                True,
                f"rule {rule.get('ID', '?')!r} expires objects"
                + (f" after {days} days" if days else ""),
            )
    return AuditCheck("lifecycle_expiry", False, "no enabled rule expires objects")


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _is_https_only_deny(statement: dict[str, Any], bucket: str) -> bool:
    """True for a statement that denies every request made without TLS."""
    if statement.get("Effect") != "Deny":
        return False
    principal = statement.get("Principal")
    everyone = principal == "*" or (
        isinstance(principal, dict) and "*" in _as_list(principal.get("AWS", []))
    )
    actions = _as_list(statement.get("Action", []))
    resources = _as_list(statement.get("Resource", []))
    bucket_arn = f"arn:aws:s3:::{bucket}"
    covers_bucket = bucket_arn in resources or "*" in resources
    covers_objects = f"{bucket_arn}/*" in resources or "*" in resources
    condition = statement.get("Condition", {}).get("Bool", {})
    secure_false = any(
        key.lower() == "aws:securetransport" and str(val).lower() == "false"
        for key, val in condition.items()
    )
    return (
        everyone
        and any(a in ("s3:*", "*") for a in actions)
        and covers_bucket
        and covers_objects
        and secure_false
    )


def check_https_only_policy(s3: Any, bucket: str) -> AuditCheck:
    value, problem = _read(
        lambda: s3.get_bucket_policy(Bucket=bucket), "NoSuchBucketPolicy"
    )
    if problem:
        return AuditCheck("https_only_policy", False, problem)
    try:
        statements = _as_list(json.loads(value["Policy"]).get("Statement", []))
    except (KeyError, ValueError, AttributeError):
        return AuditCheck("https_only_policy", False, "policy is not valid JSON")
    if any(_is_https_only_deny(s, bucket) for s in statements if isinstance(s, dict)):
        return AuditCheck("https_only_policy", True, "denies requests without TLS")
    return AuditCheck(
        "https_only_policy", False, "no Deny statement on aws:SecureTransport=false"
    )


def audit_bucket(s3: Any, bucket: str) -> list[AuditCheck]:
    """Run all five checks. Raises OpsctlError if the bucket cannot be reached."""
    with aws_errors(f"reading bucket {bucket}"):
        s3.head_bucket(Bucket=bucket)  # fail early on NoSuchBucket / no access
    return [
        check_versioning(s3, bucket),
        check_encryption(s3, bucket),
        check_public_access_block(s3, bucket),
        check_lifecycle(s3, bucket),
        check_https_only_policy(s3, bucket),
    ]


def audit_ok(checks: list[AuditCheck]) -> bool:
    return all(c.ok for c in checks)


def audit_payload(bucket: str, checks: list[AuditCheck]) -> dict[str, Any]:
    return {
        "ok": audit_ok(checks),
        "bucket": bucket,
        "checks": [asdict(c) for c in checks],
    }


def render_audit(bucket: str, checks: list[AuditCheck]) -> str:
    rows = [
        {"check": c.name, "result": "PASS" if c.ok else "FAIL", "detail": c.detail}
        for c in checks
    ]
    failed = sum(not c.ok for c in checks)
    summary = "all checks passed" if not failed else f"{failed} check(s) FAILED"
    table = render_table(["check", "result", "detail"], rows)
    return f"Audit of s3://{bucket}\n{table}\n\n{summary}"
