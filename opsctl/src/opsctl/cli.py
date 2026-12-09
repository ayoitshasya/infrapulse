"""Command line layer. Parses flags, calls plain functions, prints, sets the exit code.

All real logic lives in the other modules so it can be tested without the CLI.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

import typer

from opsctl import __version__
from opsctl.config import Settings
from opsctl.errors import OpsctlError
from opsctl.output import render_json

app = typer.Typer(
    name="opsctl",
    help="Operate InfraPulse: service status, alerts, metrics, backups, S3 and EC2.",
    epilog="Exit codes: 0 ok, 1 a check failed, 2 usage or configuration error.",
    no_args_is_help=True,
    add_completion=False,
)

JSON_OPTION = typer.Option(False, "--json", help="Machine-readable JSON output.")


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


def main() -> None:
    app()


if __name__ == "__main__":
    main()
