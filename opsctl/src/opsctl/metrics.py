"""`opsctl metrics`: request rate, p95 latency and error rate per endpoint.

The PromQL mirrors the Grafana dashboard (monitoring/grafana/dashboards), so the
numbers here and on the dashboard agree. /metrics and /health are excluded
because they are scrape and probe traffic, not user traffic.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import httpx

from opsctl.errors import ConfigError, OpsctlError
from opsctl.output import render_table
from opsctl.web import get_json

_WINDOW_RE = re.compile(r"^[1-9][0-9]*[smhd]$")
_SELECTOR = 'job="infrapulse-app", endpoint!~"/metrics|/health"'


@dataclass(frozen=True)
class EndpointMetrics:
    endpoint: str
    requests_per_second: float | None
    p95_seconds: float | None
    error_percent: float | None


def validate_window(window: str) -> str:
    """Accept Prometheus durations like 5m, 30s, 1h. Reject anything else, since
    the value is placed into a query string."""
    if not _WINDOW_RE.match(window):
        raise ConfigError(f"invalid --window {window!r}; use e.g. 5m, 30s, 1h")
    return window


def build_queries(window: str) -> dict[str, str]:
    window = validate_window(window)
    requests = f"http_requests_total{{{_SELECTOR}}}"
    errors = f'http_requests_total{{{_SELECTOR}, status_code=~"5.."}}'
    buckets = f"http_request_duration_seconds_bucket{{{_SELECTOR}}}"
    return {
        "rate": f"sum by (endpoint) (rate({requests}[{window}]))",
        "p95": (
            "histogram_quantile(0.95, sum by (le, endpoint) "
            f"(rate({buckets}[{window}])))"
        ),
        "errors": (
            f"100 * sum by (endpoint) (rate({errors}[{window}])) "
            f"/ sum by (endpoint) (rate({requests}[{window}]))"
        ),
        # Same expression as the dashboard's "Error rate (5xx %)" panel.
        "overall_errors": (
            f"100 * sum(rate({errors}[{window}])) / sum(rate({requests}[{window}]))"
        ),
    }


def _to_float(raw: object) -> float | None:
    """Prometheus sends numbers as strings, including 'NaN' (no data) and '+Inf'."""
    try:
        value = float(str(raw))
    except ValueError:
        return None
    return None if math.isnan(value) or math.isinf(value) else value


def parse_vector(payload: Any) -> dict[str, float | None]:
    """Instant-query vector -> {endpoint label: value}. No label -> key ''."""
    try:
        if payload["status"] != "success":
            raise OpsctlError("Prometheus query failed: " + str(payload.get("error")))
        result = payload["data"]["result"]
        return {
            item["metric"].get("endpoint", ""): _to_float(item["value"][1])
            for item in result
        }
    except (KeyError, TypeError, IndexError) as err:
        raise OpsctlError("unexpected response from the Prometheus query API") from err


def instant_query(
    client: httpx.Client, prometheus_url: str, query: str, timeout: float
) -> dict[str, float | None]:
    payload = get_json(
        client, f"{prometheus_url}/api/v1/query", timeout, params={"query": query}
    )
    return parse_vector(payload)


def collect_metrics(
    client: httpx.Client, prometheus_url: str, timeout: float, window: str = "5m"
) -> tuple[list[EndpointMetrics], float | None]:
    """Returns (per-endpoint metrics, overall 5xx percent)."""
    queries = build_queries(window)
    rates = instant_query(client, prometheus_url, queries["rate"], timeout)
    p95 = instant_query(client, prometheus_url, queries["p95"], timeout)
    errors = instant_query(client, prometheus_url, queries["errors"], timeout)
    overall = instant_query(client, prometheus_url, queries["overall_errors"], timeout)

    rows = []
    for endpoint in sorted(rates):
        # An endpoint with traffic but no 5xx series has a 0% error rate; the
        # division in PromQL simply returns nothing for it.
        error = errors.get(endpoint, 0.0)
        rows.append(
            EndpointMetrics(endpoint, rates[endpoint], p95.get(endpoint), error)
        )
    return rows, overall.get("")


def metrics_payload(
    rows: list[EndpointMetrics], overall: float | None, window: str
) -> dict[str, Any]:
    return {
        "ok": True,
        "window": window,
        "overall_error_percent": overall,
        "endpoints": [
            {
                "endpoint": r.endpoint,
                "requests_per_second": r.requests_per_second,
                "p95_seconds": r.p95_seconds,
                "error_percent": r.error_percent,
            }
            for r in rows
        ],
    }


def _fmt(value: float | None, digits: int, scale: float = 1.0) -> str | None:
    return None if value is None else f"{value * scale:.{digits}f}"


def render_metrics(
    rows: list[EndpointMetrics], overall: float | None, window: str
) -> str:
    if not rows:
        return f"No request traffic in the last {window}. Try: make traffic"
    table = render_table(
        ["endpoint", "req_per_s", "p95_ms", "error_pct"],
        [
            {
                "endpoint": r.endpoint,
                "req_per_s": _fmt(r.requests_per_second, 2),
                "p95_ms": _fmt(r.p95_seconds, 1, 1000),
                "error_pct": _fmt(r.error_percent, 1),
            }
            for r in rows
        ],
    )
    summary = f"overall 5xx error rate: {_fmt(overall, 1) or '-'}%  (window {window})"
    return f"{table}\n\n{summary}"
