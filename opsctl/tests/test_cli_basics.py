import subprocess
import sys

import typer
from typer.testing import CliRunner

from opsctl import __version__
from opsctl.cli import app, guarded
from opsctl.errors import ConfigError, OpsctlError

runner = CliRunner()


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert f"opsctl {__version__}" in result.output


def test_help_mentions_exit_codes() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Exit codes" in result.output


def test_python_dash_m_works() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "opsctl", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0
    assert "opsctl" in proc.stdout


def test_guarded_maps_errors_to_exit_codes(capsys) -> None:
    @guarded
    def boom() -> None:
        raise OpsctlError("something failed")

    @guarded
    def bad_config() -> None:
        raise ConfigError("missing setting")

    for func, code in ((boom, 1), (bad_config, 2)):
        try:
            func()
        except typer.Exit as exit_:
            assert exit_.exit_code == code
        else:  # pragma: no cover
            raise AssertionError("expected typer.Exit")
    assert "error: something failed" in capsys.readouterr().err
