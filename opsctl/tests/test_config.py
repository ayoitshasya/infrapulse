import pytest

from opsctl.config import Settings
from opsctl.errors import ConfigError


def test_defaults_point_at_the_local_stack() -> None:
    s = Settings.from_env({})
    assert s.app_url == "http://127.0.0.1:8000"
    assert s.prometheus_url == "http://127.0.0.1:9090"
    assert s.grafana_url == "http://127.0.0.1:3000"
    assert s.region == "ap-south-1"
    assert s.bucket is None
    assert s.backup_prefix == "backups/"
    assert s.backup_max_age_hours == 26


def test_environment_overrides_and_normalisation() -> None:
    s = Settings.from_env(
        {
            "OPSCTL_PROMETHEUS_URL": "http://prom.example:9090/",
            "OPSCTL_BUCKET": "infrapulse-backups-1a2b3c4d",
            "OPSCTL_REGION": "eu-west-1",
            "OPSCTL_HTTP_TIMEOUT": "2.5",
            "OPSCTL_BACKUP_PREFIX": "/nightly",
            "OPSCTL_BACKUP_MAX_AGE_HOURS": "30",
        }
    )
    assert s.prometheus_url == "http://prom.example:9090"  # trailing slash removed
    assert s.bucket == "infrapulse-backups-1a2b3c4d"
    assert s.region == "eu-west-1"
    assert s.http_timeout == 2.5
    assert s.backup_prefix == "nightly/"
    assert s.backup_max_age_hours == 30


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OPSCTL_APP_URL", "not-a-url"),
        ("OPSCTL_APP_URL", "ftp://host"),
        ("OPSCTL_HTTP_TIMEOUT", "abc"),
        ("OPSCTL_HTTP_TIMEOUT", "0"),
        ("OPSCTL_HTTP_TIMEOUT", "-1"),
        ("OPSCTL_REGION", "mumbai"),
        ("OPSCTL_BUCKET", "Bad_Bucket"),
        ("OPSCTL_BACKUP_MAX_AGE_HOURS", "nope"),
        ("OPSCTL_BACKUP_PREFIX", "/"),
    ],
)
def test_invalid_values_raise_config_error(name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({name: value})


def test_require_bucket() -> None:
    with pytest.raises(ConfigError, match="OPSCTL_BUCKET"):
        Settings.from_env({}).require_bucket()
    assert (
        Settings.from_env({"OPSCTL_BUCKET": "my-bucket"}).require_bucket()
        == "my-bucket"
    )


def test_config_error_exit_code_is_2() -> None:
    assert ConfigError("x").exit_code == 2
