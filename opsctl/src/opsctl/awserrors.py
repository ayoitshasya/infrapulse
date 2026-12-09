"""Translate boto3/botocore exceptions into opsctl errors (and exit codes)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    NoRegionError,
    PartialCredentialsError,
    ProfileNotFound,
)

from opsctl.errors import ConfigError, OpsctlError

_CREDENTIAL_ERRORS = (
    NoCredentialsError,
    PartialCredentialsError,
    ProfileNotFound,
    NoRegionError,
)


@contextmanager
def aws_errors(action: str) -> Iterator[None]:
    """Wrap AWS calls: missing credentials are a config problem (exit 2), any
    other AWS failure is an operational one (exit 1)."""
    try:
        yield
    except _CREDENTIAL_ERRORS as err:
        raise ConfigError(
            "no usable AWS credentials found. Configure them the usual way "
            "(AWS_PROFILE, SSO login or an instance role)."
        ) from err
    except ClientError as err:
        error = err.response.get("Error", {})
        code = error.get("Code", "Unknown")
        raise OpsctlError(
            f"{action} failed: {code}: {error.get('Message', '')}"
        ) from err
    except BotoCoreError as err:
        raise OpsctlError(f"{action} failed: {type(err).__name__}") from err
