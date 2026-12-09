"""Helpers that build fake AWS resources inside moto."""

from __future__ import annotations

import functools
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


def ec2_client() -> Any:
    return boto3.client("ec2", region_name=REGION)


@functools.cache
def _default_image_id() -> str:
    """moto ships a fixed catalogue of AMIs; looking one up is slow, so do it once."""
    return ec2_client().describe_images()["Images"][0]["ImageId"]


def launch_instance(
    tags: dict[str, str] | None = None,
    state: str = "running",
    instance_type: str = "t3.micro",
) -> str:
    """Create an instance in moto with the given tags, in the given state."""
    ec2 = ec2_client()
    image_id = _default_image_id()
    params: dict[str, Any] = {
        "ImageId": image_id,
        "MinCount": 1,
        "MaxCount": 1,
        "InstanceType": instance_type,
    }
    if tags:
        params["TagSpecifications"] = [
            {
                "ResourceType": "instance",
                "Tags": [{"Key": k, "Value": v} for k, v in tags.items()],
            }
        ]
    instance_id = ec2.run_instances(**params)["Instances"][0]["InstanceId"]
    if state == "stopped":
        ec2.stop_instances(InstanceIds=[instance_id])
    elif state == "terminated":
        ec2.terminate_instances(InstanceIds=[instance_id])
    return instance_id


def instance_state(instance_id: str) -> str:
    reservations = ec2_client().describe_instances(InstanceIds=[instance_id])
    return reservations["Reservations"][0]["Instances"][0]["State"]["Name"]
