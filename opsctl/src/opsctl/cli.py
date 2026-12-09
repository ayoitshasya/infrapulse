"""Command line layer. Parses flags, calls plain functions, prints, sets the exit code.

All real logic lives in the other modules so it can be tested without the CLI.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import typer

from opsctl import __version__
from opsctl.alerts import alerts_payload, any_firing, fetch_alerts, render_alerts
from opsctl.backups import (
    check_freshness,
    check_payload,
    list_backups,
    list_payload,
    render_list,
)
from opsctl.clients import make_docker_client, make_http_client, make_s3_client
from opsctl.config import Settings
from opsctl.errors import OpsctlError
from opsctl.metrics import (
    collect_metrics,
    metrics_payload,
    render_metrics,
    validate_window,
)
from opsctl.output import render_json
from opsctl.s3_audit import audit_bucket, audit_ok, audit_payload, render_audit
from opsctl.status import collect_status, render_status

app = typer.Typer(
    name="opsctl",
    help="Operate InfraPulse: service status, alerts, metrics, backups, S3 and EC2.",
    epilog="Exit codes: 0 ok, 1 a check failed, 2 usage or configuration error.",
    no_args_is_help=True,
    add_completion=False,
)

backups_app = typer.Typer(
    help="List and check backups in the S3 bucket.", no_args_is_help=True
)
app.add_typer(backups_app, name="backups")
s3_app = typer.Typer(help="Audit the backup bucket.", no_args_is_help=True)
app.add_typer(s3_app, name="s3")

JSON_OPTION = typer.Option(False, "--json", help="Machine-readable JSON output.")


def _now() -> datetime:
    """Current UTC time. A function so tests can replace the clock."""
    return datetime.now(UTC)


def guarded[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Turn OpsctlError into a one-line message on stderr and the right exit code."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except OpsctlError as err:
            typer.echo(f"error: {err}", err=True)
            raise typer.Exit(err.exit_code) from err

    return wrapper


def load_settings() -> Settings:
    """Read OPSCTL_* settings (raises ConfigError, exit code 2, when invalid)."""
    return Settings.from_env()


def emit(text: str, payload: dict[str, Any], json_output: bool) -> None:
    """Print the table text, or the JSON payload when --json was given."""
    typer.echo(render_json(payload) if json_output else text)


def finish(ok: bool) -> None:
    """Exit 0 when everything is fine, 1 when a check failed."""
    raise typer.Exit(0 if ok else 1)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"opsctl {__version__}")
        raise typer.Exit(0)


@app.callback()
def root(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Command group entry point (see the epilog for exit codes)."""


@app.command()
@guarded
def status(json_output: bool = JSON_OPTION) -> None:
    """Check the app, Prometheus, Grafana and the compose containers."""
    settings = load_settings()
    with make_http_client(settings) as http_client:
        report = collect_status(settings, http_client, make_docker_client(settings))
    emit(render_status(report), report.to_dict(), json_output)
    finish(report.ok)


@app.command()
@guarded
def alerts(json_output: bool = JSON_OPTION) -> None:
    """Show active Prometheus alerts. Exit 1 if any alert is firing."""
    settings = load_settings()
    with make_http_client(settings) as http_client:
        found = fetch_alerts(
            http_client, settings.prometheus_url, settings.http_timeout
        )
    now = _now()
    emit(render_alerts(found, now), alerts_payload(found, now), json_output)
    finish(not any_firing(found))


@app.command()
@guarded
def metrics(
    window: str = typer.Option("5m", "--window", help="Rate window, e.g. 5m, 30s, 1h."),
    json_output: bool = JSON_OPTION,
) -> None:
    """Request rate, p95 latency and 5xx error rate per endpoint."""
    window = validate_window(window)
    settings = load_settings()
    with make_http_client(settings) as http_client:
        rows, overall = collect_metrics(
            http_client, settings.prometheus_url, settings.http_timeout, window
        )
    emit(
        render_metrics(rows, overall, window),
        metrics_payload(rows, overall, window),
        json_output,
    )


@backups_app.command("list")
@guarded
def backups_list(
    limit: int = typer.Option(
        0, "--limit", min=0, help="Show only the newest N (0 = all)."
    ),
    json_output: bool = JSON_OPTION,
) -> None:
    """List backups under the backups/ prefix, newest first."""
    settings = load_settings()
    bucket = settings.require_bucket()
    found = list_backups(make_s3_client(settings), bucket, settings.backup_prefix)
    if limit:
        found = found[:limit]
    now = _now()
    emit(
        render_list(bucket, settings.backup_prefix, found, now),
        list_payload(bucket, found, now),
        json_output,
    )


@backups_app.command("check")
@guarded
def backups_check(
    max_age_hours: float = typer.Option(
        0.0,
        "--max-age-hours",
        min=0.0,
        help="Override OPSCTL_BACKUP_MAX_AGE_HOURS (26).",
    ),
    json_output: bool = JSON_OPTION,
) -> None:
    """Exit 1 if the newest backup is older than the limit (or none exist)."""
    settings = load_settings()
    bucket = settings.require_bucket()
    limit = max_age_hours or settings.backup_max_age_hours
    found = list_backups(make_s3_client(settings), bucket, settings.backup_prefix)
    now = _now()
    result = check_freshness(found, limit, now)
    emit(result.message, check_payload(result, now), json_output)
    finish(result.ok)


@s3_app.command("audit")
@guarded
def s3_audit(json_output: bool = JSON_OPTION) -> None:
    """Check versioning, encryption, public access block, lifecycle and HTTPS-only."""
    settings = load_settings()
    bucket = settings.require_bucket()
    checks = audit_bucket(make_s3_client(settings), bucket)
    emit(render_audit(bucket, checks), audit_payload(bucket, checks), json_output)
    finish(audit_ok(checks))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
