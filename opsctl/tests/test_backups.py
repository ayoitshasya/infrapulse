import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from opsctl import cli
from opsctl.backups import Backup, check_freshness, list_backups
from opsctl.clients import make_s3_client
from opsctl.config import Settings
from opsctl.errors import ConfigError, OpsctlError
from tests.aws_helpers import make_bucket, put_object

runner = CliRunner()
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def backup(name: str, hours_ago: float) -> Backup:
    return Backup(f"backups/{name}", 100, NOW - timedelta(hours=hours_ago))


# ---- pure logic ----------------------------------------------------------------


def test_fresh_backup_passes() -> None:
    result = check_freshness([backup("new.tar.gz", 3)], 26, NOW)
    assert result.ok
    assert "OK" in result.message
    assert "3h 0m" in result.message


def test_old_backup_fails() -> None:
    result = check_freshness([backup("old.tar.gz", 30)], 26, NOW)
    assert not result.ok
    assert "TOO OLD" in result.message


def test_exactly_at_the_limit_passes() -> None:
    assert check_freshness([backup("x.tar.gz", 26)], 26, NOW).ok


def test_no_backups_fails() -> None:
    result = check_freshness([], 26, NOW)
    assert not result.ok
    assert result.message == "no backups found"


# ---- listing against moto --------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_list_filters_prefix_and_folder_markers() -> None:
    bucket = make_bucket()
    for key in (
        "backups/infrapulse-backup-1.tar.gz",
        "backups/infrapulse-backup-2.tar.gz",
        "backups/",  # console "folder"
        "backups-old/stale.tar.gz",  # shares the text prefix but is another folder
        "other/file.txt",
    ):
        put_object(bucket, key)
    found = list_backups(make_s3_client(Settings()), bucket, "backups/")
    assert sorted(b.name for b in found) == [
        "infrapulse-backup-1.tar.gz",
        "infrapulse-backup-2.tar.gz",
    ]


@pytest.mark.usefixtures("aws")
def test_list_is_newest_first_and_reports_size() -> None:
    bucket = make_bucket()
    put_object(bucket, "backups/a.tar.gz", b"x" * 10)
    put_object(bucket, "backups/b.tar.gz", b"y" * 2048)
    found = list_backups(make_s3_client(Settings()), bucket, "backups/")
    assert {b.key: b.size for b in found} == {
        "backups/a.tar.gz": 10,
        "backups/b.tar.gz": 2048,
    }
    stamps = [b.last_modified for b in found]
    assert stamps == sorted(stamps, reverse=True)


@pytest.mark.usefixtures("aws")
def test_pagination_follows_many_small_pages() -> None:
    bucket = make_bucket()
    for i in range(23):
        put_object(bucket, f"backups/b{i:02d}.tar.gz")
    found = list_backups(make_s3_client(Settings()), bucket, "backups/", page_size=5)
    assert len(found) == 23  # five pages of up to 5
    assert len({b.key for b in found}) == 23  # no duplicates


@pytest.mark.usefixtures("aws")
def test_more_than_one_real_page_of_results() -> None:
    """S3 returns at most 1000 keys per call; 1005 objects need a second page."""
    bucket = make_bucket()
    for i in range(1005):
        put_object(bucket, f"backups/b{i:04d}.tar.gz", b"")
    found = list_backups(make_s3_client(Settings()), bucket, "backups/")
    assert len(found) == 1005


@pytest.mark.usefixtures("aws")
def test_missing_bucket_is_a_readable_error() -> None:
    with pytest.raises(OpsctlError, match="NoSuchBucket"):
        list_backups(make_s3_client(Settings()), "no-such-bucket-here", "backups/")


# ---- CLI ---------------------------------------------------------------------------


@pytest.fixture
def bucket_env(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("OPSCTL_BUCKET", "infrapulse-backups-test")
    return "infrapulse-backups-test"


@pytest.mark.usefixtures("aws")
def test_cli_list_table_and_json(bucket_env: str) -> None:
    make_bucket(bucket_env)
    put_object(
        bucket_env, "backups/infrapulse-backup-20261209T020000Z.tar.gz", b"z" * 3000
    )
    table = runner.invoke(cli.app, ["backups", "list"])
    assert table.exit_code == 0, table.output
    assert "infrapulse-backup-20261209T020000Z.tar.gz" in table.output
    assert "2.9 KiB" in table.output
    data = json.loads(runner.invoke(cli.app, ["backups", "list", "--json"]).output)
    assert data["backups"][0]["size_bytes"] == 3000


@pytest.mark.usefixtures("aws")
def test_cli_list_empty_and_limit(bucket_env: str) -> None:
    make_bucket(bucket_env)
    assert "No backups" in runner.invoke(cli.app, ["backups", "list"]).output
    for i in range(3):
        put_object(bucket_env, f"backups/b{i}.tar.gz")
    limited = json.loads(
        runner.invoke(cli.app, ["backups", "list", "--limit", "2", "--json"]).output
    )
    assert len(limited["backups"]) == 2


@pytest.mark.usefixtures("aws")
def test_cli_check_fresh_exit_0(bucket_env: str) -> None:
    make_bucket(bucket_env)
    put_object(bucket_env, "backups/b.tar.gz")
    result = runner.invoke(cli.app, ["backups", "check"])
    assert result.exit_code == 0, result.output
    assert "OK" in result.output


@pytest.mark.usefixtures("aws")
def test_cli_check_too_old_exit_1(
    bucket_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_bucket(bucket_env)
    put_object(bucket_env, "backups/b.tar.gz")
    monkeypatch.setattr(cli, "_now", lambda: datetime.now(UTC) + timedelta(hours=30))
    result = runner.invoke(cli.app, ["backups", "check", "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["ok"] is False
    assert data["age_hours"] == pytest.approx(30, abs=0.1)


@pytest.mark.usefixtures("aws")
def test_cli_check_limit_is_configurable(
    bucket_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_bucket(bucket_env)
    put_object(bucket_env, "backups/b.tar.gz")
    monkeypatch.setattr(cli, "_now", lambda: datetime.now(UTC) + timedelta(hours=30))
    assert (
        runner.invoke(cli.app, ["backups", "check", "--max-age-hours", "48"]).exit_code
        == 0
    )
    monkeypatch.setenv("OPSCTL_BACKUP_MAX_AGE_HOURS", "12")
    assert runner.invoke(cli.app, ["backups", "check"]).exit_code == 1


@pytest.mark.usefixtures("aws")
def test_cli_check_no_backups_exit_1(bucket_env: str) -> None:
    make_bucket(bucket_env)
    result = runner.invoke(cli.app, ["backups", "check"])
    assert result.exit_code == 1
    assert "no backups found" in result.output


def test_cli_missing_bucket_setting_exit_2() -> None:
    for args in (["backups", "list"], ["backups", "check"]):
        result = runner.invoke(cli.app, args)
        assert result.exit_code == 2
        assert "OPSCTL_BUCKET" in result.output


@pytest.mark.usefixtures("aws")
def test_cli_unknown_bucket_exit_1(bucket_env: str) -> None:
    result = runner.invoke(cli.app, ["backups", "list"])
    assert result.exit_code == 1
    assert "NoSuchBucket" in result.output


def test_config_error_type_for_missing_bucket() -> None:
    with pytest.raises(ConfigError):
        Settings().require_bucket()
