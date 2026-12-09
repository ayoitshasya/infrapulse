"""Factories for the HTTP, AWS and Docker clients.

They are the only place that creates clients, so tests can replace them and the
rest of the code just receives a client as an argument (dependency injection).
Credentials are never read here: boto3 finds them itself (environment, profile,
SSO, instance role) in its standard order.
"""

from __future__ import annotations

from typing import Any

import boto3
import docker
import httpx
from botocore.config import Config

from opsctl.config import Settings


def make_http_client(settings: Settings) -> httpx.Client:
    return httpx.Client(timeout=settings.http_timeout)


def _boto_config(settings: Settings) -> Config:
    # Timeouts on every AWS call, plus a few automatic retries for throttling.
    return Config(
        region_name=settings.region,
        connect_timeout=settings.http_timeout,
        read_timeout=max(settings.http_timeout, 10.0),
        retries={"max_attempts": 3, "mode": "standard"},
    )


def make_s3_client(settings: Settings) -> Any:
    return boto3.client("s3", config=_boto_config(settings))


def make_ec2_client(settings: Settings) -> Any:
    return boto3.client("ec2", config=_boto_config(settings))


def make_docker_client(settings: Settings) -> Any:
    return docker.from_env(timeout=max(int(settings.http_timeout), 1))
