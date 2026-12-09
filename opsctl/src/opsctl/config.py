"""Settings, read from OPSCTL_* environment variables.

Defaults point at the local docker compose stack, so a bare `opsctl status`
works on a developer machine. Nothing secret is read here: AWS credentials come
from boto3's own credential chain and the Grafana health endpoint needs no
password.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse

from opsctl.errors import ConfigError

_REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    if value <= 0:
        raise ConfigError(f"{name} must be greater than 0, got {raw!r}")
    return value


def _env_url(env: Mapping[str, str], name: str, default: str) -> str:
    raw = (env.get(name) or default).strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError(f"{name} must be an http(s) URL, got {raw!r}")
    return raw.rstrip("/")


@dataclass(frozen=True)
class Settings:
    """All configuration in one immutable object, passed to the functions."""

    app_url: str = "http://127.0.0.1:8000"
    prometheus_url: str = "http://127.0.0.1:9090"
    grafana_url: str = "http://127.0.0.1:3000"
    bucket: str | None = None
    region: str = "ap-south-1"
    http_timeout: float = 5.0
    compose_project: str = "infrapulse"
    backup_prefix: str = "backups/"
    backup_max_age_hours: float = 26.0
    project_tag: str = "infrapulse"
    inventory_dir: str = "ansible/inventory"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build settings from the environment (or any mapping, for tests)."""
        env = os.environ if env is None else env

        bucket = (env.get("OPSCTL_BUCKET") or "").strip() or None
        if bucket is not None and not _BUCKET_RE.match(bucket):
            raise ConfigError(f"OPSCTL_BUCKET is not a valid bucket name: {bucket!r}")

        region = (env.get("OPSCTL_REGION") or cls.region).strip()
        if not _REGION_RE.match(region):
            raise ConfigError(f"OPSCTL_REGION is not a valid region: {region!r}")

        prefix = (env.get("OPSCTL_BACKUP_PREFIX") or cls.backup_prefix).strip()
        prefix = prefix.lstrip("/")
        if not prefix:
            raise ConfigError("OPSCTL_BACKUP_PREFIX must not be empty")
        if not prefix.endswith("/"):
            prefix += "/"

        project = (env.get("OPSCTL_COMPOSE_PROJECT") or cls.compose_project).strip()
        tag = (env.get("OPSCTL_PROJECT_TAG") or cls.project_tag).strip()
        if not project or not tag:
            raise ConfigError("compose project and project tag must not be empty")

        return cls(
            app_url=_env_url(env, "OPSCTL_APP_URL", cls.app_url),
            prometheus_url=_env_url(env, "OPSCTL_PROMETHEUS_URL", cls.prometheus_url),
            grafana_url=_env_url(env, "OPSCTL_GRAFANA_URL", cls.grafana_url),
            bucket=bucket,
            region=region,
            http_timeout=_env_float(env, "OPSCTL_HTTP_TIMEOUT", cls.http_timeout),
            compose_project=project,
            backup_prefix=prefix,
            backup_max_age_hours=_env_float(
                env, "OPSCTL_BACKUP_MAX_AGE_HOURS", cls.backup_max_age_hours
            ),
            project_tag=tag,
            inventory_dir=(env.get("OPSCTL_INVENTORY_DIR") or cls.inventory_dir),
        )

    def require_bucket(self) -> str:
        """Return the bucket name or fail with a clear configuration error."""
        if not self.bucket:
            raise ConfigError("OPSCTL_BUCKET is not set (the S3 backup bucket name)")
        return self.bucket
