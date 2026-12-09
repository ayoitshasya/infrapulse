"""`opsctl backups`: list backups in S3 and check that the newest is recent."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from opsctl.awserrors import aws_errors
from opsctl.output import humanize_age, humanize_size, render_table


@dataclass(frozen=True)
class Backup:
    key: str
    size: int
    last_modified: datetime

    @property
    def name(self) -> str:
        return self.key.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class FreshnessResult:
    ok: bool
    message: str
    newest: Backup | None
    age: timedelta | None
    max_age_hours: float


def list_backups(
    s3: Any, bucket: str, prefix: str, page_size: int | None = None
) -> list[Backup]:
    """All objects under `prefix`, newest first.

    A bucket can hold more than 1000 objects, and one S3 call returns at most
    1000. The paginator follows the continuation tokens for us. `page_size`
    exists so tests can force many small pages.
    """
    pagination: dict[str, int] = {"PageSize": page_size} if page_size else {}
    backups: list[Backup] = []
    with aws_errors(f"listing s3://{bucket}/{prefix}"):
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(
            Bucket=bucket, Prefix=prefix, PaginationConfig=pagination
        ):
            for obj in page.get("Contents", []):
                if obj["Key"].endswith("/"):  # console-created "folder" marker
                    continue
                backups.append(Backup(obj["Key"], obj["Size"], obj["LastModified"]))
    return sorted(backups, key=lambda b: (b.last_modified, b.key), reverse=True)


def check_freshness(
    backups: list[Backup], max_age_hours: float, now: datetime
) -> FreshnessResult:
    """Is the newest backup younger than the limit? No backups at all is a failure."""
    if not backups:
        return FreshnessResult(False, "no backups found", None, None, max_age_hours)
    newest = backups[0]
    age = now - newest.last_modified
    limit = timedelta(hours=max_age_hours)
    ok = age <= limit
    verdict = "OK" if ok else "TOO OLD"
    message = (
        f"{verdict}: newest backup {newest.name} is {humanize_age(age)} old "
        f"(limit {max_age_hours:g}h)"
    )
    return FreshnessResult(ok, message, newest, age, max_age_hours)


def _backup_dict(b: Backup, now: datetime) -> dict[str, Any]:
    return {
        "key": b.key,
        "size_bytes": b.size,
        "last_modified": b.last_modified.isoformat(),
        "age_seconds": max(int((now - b.last_modified).total_seconds()), 0),
    }


def list_payload(bucket: str, backups: list[Backup], now: datetime) -> dict[str, Any]:
    return {
        "ok": True,
        "bucket": bucket,
        "backups": [_backup_dict(b, now) for b in backups],
    }


def render_list(bucket: str, prefix: str, backups: list[Backup], now: datetime) -> str:
    if not backups:
        return f"No backups under s3://{bucket}/{prefix}"
    rows = [
        {
            "backup": b.name,
            "size": humanize_size(b.size),
            "modified": b.last_modified.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "age": humanize_age(now - b.last_modified),
        }
        for b in backups
    ]
    return render_table(["backup", "size", "modified", "age"], rows)


def check_payload(result: FreshnessResult, now: datetime) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "message": result.message,
        "max_age_hours": result.max_age_hours,
        "age_hours": (
            round(result.age.total_seconds() / 3600, 2) if result.age else None
        ),
        "newest": _backup_dict(result.newest, now) if result.newest else None,
    }
