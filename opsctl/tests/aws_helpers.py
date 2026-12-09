"""Helpers that build fake AWS resources inside moto."""

from __future__ import annotations

from typing import Any

import boto3

from tests.conftest import REGION


def s3_client() -> Any:
    return boto3.client("s3", region_name=REGION)


def make_bucket(name: str = "infrapulse-backups-test") -> str:
    s3_client().create_bucket(
        Bucket=name, CreateBucketConfiguration={"LocationConstraint": REGION}
    )
    return name


def put_object(bucket: str, key: str, body: bytes = b"data") -> None:
    s3_client().put_object(Bucket=bucket, Key=key, Body=body)
