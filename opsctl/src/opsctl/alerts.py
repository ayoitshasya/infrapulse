"""`opsctl alerts`: active alerts from the Prometheus API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from opsctl.errors import OpsctlError
from opsctl.output import humanize_age, render_table
from opsctl.web import get_json

_SEVERITY_ORDER = {"critical": 0, "warning": 1}
_STATE_ORDER = {"firing": 0, "pending": 1}


@dataclass(frozen=True)
class Alert:
    name: str
    severity: str
    state: str  # "firing" or "pending"
    active_since: datetime | None
    summary: str

    @property
    def firing(self) -> bool:
        return self.state == "firing"


def parse_time(value: object) -> datetime | None:
    """Parse Prometheus timestamps (RFC 3339, up to nanoseconds). None if unknown."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.year < 2000:  # Prometheus uses 0001-01-01 for "not set"
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_alerts(payload: Any) -> list[Alert]:
    """Turn the /api/v1/alerts JSON into Alert objects (sorted, worst first)."""
    try:
        if payload["status"] != "success":
            raise OpsctlError(
                "Prometheus answered with status " + str(payload["status"])
            )
        raw_alerts = payload["data"]["alerts"]
    except (KeyError, TypeError) as err:
        raise OpsctlError("unexpected response from the Prometheus alerts API") from err

    alerts = []
    for raw in raw_alerts:
        labels = raw.get("labels", {})
        alerts.append(
            Alert(
                name=labels.get("alertname", "unknown"),
                severity=labels.get("severity", "none"),
                state=raw.get("state", "unknown"),
                active_since=parse_time(raw.get("activeAt")),
                summary=raw.get("annotations", {}).get("summary", ""),
            )
        )
    return sorted(
        alerts,
        key=lambda a: (
            _STATE_ORDER.get(a.state, 9),
            _SEVERITY_ORDER.get(a.severity, 9),
            a.name,
        ),
    )


def fetch_alerts(
    client: httpx.Client, prometheus_url: str, timeout: float
) -> list[Alert]:
    return parse_alerts(get_json(client, f"{prometheus_url}/api/v1/alerts", timeout))


def any_firing(alerts: list[Alert]) -> bool:
    return any(a.firing for a in alerts)


def alerts_payload(alerts: list[Alert], now: datetime) -> dict[str, Any]:
    return {
        "ok": not any_firing(alerts),
        "alerts": [
            {
                "name": a.name,
                "severity": a.severity,
                "state": a.state,
                "active_since": a.active_since.isoformat() if a.active_since else None,
                "age_seconds": (
                    int((now - a.active_since).total_seconds())
                    if a.active_since
                    else None
                ),
                "summary": a.summary,
            }
            for a in alerts
        ],
    }


def render_alerts(alerts: list[Alert], now: datetime) -> str:
    if not alerts:
        return "No active alerts."
    rows = [
        {
            "alert": a.name,
            "severity": a.severity,
            "state": a.state,
            "since": a.active_since.strftime("%Y-%m-%d %H:%M:%S UTC")
            if a.active_since
            else None,
            "age": humanize_age(now - a.active_since) if a.active_since else None,
        }
        for a in alerts
    ]
    table = render_table(["alert", "severity", "state", "since", "age"], rows)
    firing = sum(a.firing for a in alerts)
    return f"{table}\n\n{firing} firing, {len(alerts) - firing} pending"
