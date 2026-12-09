"""Shared test setup.

Two autouse safety nets make it impossible for a test to reach real AWS:
1. fake credentials replace whatever is configured on this machine, and
2. every non-loopback network connection raises an error.
AWS calls only work inside moto's in-process mock (the `aws` fixture).
"""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest
from moto import mock_aws

REGION = "ap-south-1"


@pytest.fixture(autouse=True)
def _fake_aws_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force fake credentials and drop anything that points at a real account."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    # Do not read the developer's real ~/.aws files.
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/nonexistent/credentials")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent/config")
    for name in ("AWS_PROFILE", "AWS_ENDPOINT_URL", "AWS_ROLE_ARN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _clean_opsctl_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must not depend on OPSCTL_* variables set in the developer's shell."""
    import os

    for name in [n for n in os.environ if n.startswith("OPSCTL_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _block_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse any connection that is not to the local machine."""
    real_connect = socket.socket.connect

    def guarded_connect(self: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"tests must not use the network (tried {host!r})")
        return real_connect(self, address)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.fixture
def aws() -> Iterator[None]:
    """Activate moto: all boto3 calls in the test hit an in-memory fake AWS."""
    with mock_aws():
        yield
