"""Small HTTP helpers. Every request has an explicit timeout and every failure
becomes a short, readable message instead of a traceback."""

from __future__ import annotations

from typing import Any

import httpx

from opsctl.errors import OpsctlError


def describe_http_error(err: Exception, timeout: float) -> str:
    """One-line explanation for a failed request (never includes headers or bodies)."""
    if isinstance(err, httpx.TimeoutException):
        return f"timed out after {timeout:g}s"
    if isinstance(err, httpx.ConnectError):
        return "connection failed (is the service running?)"
    if isinstance(err, httpx.HTTPStatusError):
        return f"HTTP {err.response.status_code}"
    if isinstance(err, ValueError):
        return "response was not valid JSON"
    return f"request failed ({type(err).__name__})"


def get_response(
    client: httpx.Client,
    url: str,
    timeout: float,
    params: dict[str, str] | None = None,
) -> httpx.Response:
    """GET and require a 2xx answer. Raises OpsctlError with a readable reason."""
    try:
        response = client.get(url, timeout=timeout, params=params)
        response.raise_for_status()
    except httpx.HTTPError as err:
        raise OpsctlError(f"{url}: {describe_http_error(err, timeout)}") from err
    return response


def get_json(
    client: httpx.Client,
    url: str,
    timeout: float,
    params: dict[str, str] | None = None,
) -> Any:
    """GET a JSON document (or raise OpsctlError)."""
    response = get_response(client, url, timeout, params)
    try:
        return response.json()
    except ValueError as err:
        raise OpsctlError(f"{url}: {describe_http_error(err, timeout)}") from err
