"""Command line layer. Parses flags, calls plain functions, prints, sets the exit code.

All real logic lives in the other modules so it can be tested without the CLI.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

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
from opsctl.clients import (
    make_docker_client,
    make_ec2_client,
    make_http_client,
    make_s3_client,
)
from opsctl.config import Settings
from opsctl.ec2 import (
    change_payload,
    change_state,
    find_instances,
    render_change,
    status_payload,
)
from opsctl.ec2 import (
    render_status as render_ec2_status,
)
from opsctl.errors import ConfigError, OpsctlError
from opsctl.inventory import render_sync, sync_inventory, sync_payload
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
ec2_app = typer.Typer(
    help="Show, start and stop the Project=infrapulse EC2 instances.",
    no_args_is_help=True,
)
app.add_typer(ec2_app, name="ec2")
inventory_app = typer.Typer(
    help="Keep the Ansible inventory in step with the server's IP.",
    no_args_is_help=True,
)
app.add_typer(inventory_app, name="inventory")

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


INSTANCE_ID_OPTION = typer.Option(
    None,
    "--instance-id",
    help="Limit to this instance (repeatable). It must carry the project tag.",
)
YES_OPTION = typer.Option(False, "--yes", help="Confirm that you really want this.")
DRY_RUN_OPTION = typer.Option(
    False, "--dry-run", help="Show what would happen; send nothing to AWS."
)


@ec2_app.command("status")
@guarded
def ec2_status(json_output: bool = JSON_OPTION) -> None:
    """Show the instances tagged Project=infrapulse. Exit 1 if there are none."""
    settings = load_settings()
    found = find_instances(make_ec2_client(settings), settings.project_tag)
    emit(
        render_ec2_status(found, settings.project_tag),
        status_payload(found),
        json_output,
    )
    finish(bool(found))


def _change(
    action: Literal["start", "stop"],
    instance_ids: list[str] | None,
    yes: bool,
    dry_run: bool,
    json_output: bool,
) -> None:
    if not (yes or dry_run):
        raise ConfigError(
            f"refusing to {action} instances without --yes "
            "(or use --dry-run to preview)"
        )
    settings = load_settings()
    result = change_state(
        make_ec2_client(settings),
        action,
        settings.project_tag,
        instance_ids=instance_ids,
        dry_run=dry_run,
    )
    emit(render_change(result), change_payload(result), json_output)


@ec2_app.command("start")
@guarded
def ec2_start(
    instance_id: list[str] | None = INSTANCE_ID_OPTION,
    yes: bool = YES_OPTION,
    dry_run: bool = DRY_RUN_OPTION,
    json_output: bool = JSON_OPTION,
) -> None:
    """Start stopped instances tagged Project=infrapulse (needs --yes)."""
    _change("start", instance_id, yes, dry_run, json_output)


@ec2_app.command("stop")
@guarded
def ec2_stop(
    instance_id: list[str] | None = INSTANCE_ID_OPTION,
    yes: bool = YES_OPTION,
    dry_run: bool = DRY_RUN_OPTION,
    json_output: bool = JSON_OPTION,
) -> None:
    """Stop running instances tagged Project=infrapulse (needs --yes)."""
    _change("stop", instance_id, yes, dry_run, json_output)


@inventory_app.command("sync")
@guarded
def inventory_sync(
    force: bool = typer.Option(
        False, "--force", help="Overwrite an existing hosts.ini."
    ),
    json_output: bool = JSON_OPTION,
) -> None:
    """Write ansible/inventory/hosts.ini from the example, using the live public IP."""
    settings = load_settings()
    result = sync_inventory(
        make_ec2_client(settings),
        settings.project_tag,
        Path(settings.inventory_dir),
        force=force,
    )
    emit(render_sync(result), sync_payload(result), json_output)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
