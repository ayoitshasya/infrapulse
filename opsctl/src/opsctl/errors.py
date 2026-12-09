"""Exceptions that map to process exit codes.

Exit code convention for every command:
    0  everything is fine
    1  a check failed or an operation could not be completed
    2  usage or configuration error (bad flag, missing setting, refused target)
"""

from __future__ import annotations


class OpsctlError(Exception):
    """An operational failure: reported as one line, exit code 1."""

    exit_code = 1


class ConfigError(OpsctlError):
    """Bad or missing configuration, or an unsafe request: exit code 2."""

    exit_code = 2
