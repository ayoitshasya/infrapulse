import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from typer.testing import CliRunner

from opsctl import cli
from opsctl.alerts import (
    alerts_payload,
    any_firing,
    fetch_alerts,
    parse_alerts,
    parse_time,
    render_alerts,
)
from opsctl.errors import OpsctlError

URL = "http://127.0.0.1:9090/api/v1/alerts"
NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
runner = CliRunner()


def alert(
    name: str, state: str, severity: str = "warning", active_at: str = ""
) -> dict:
    return {
        "labels": {"alertname": name, "severity": severity},
        "annotations": {"summary": f"{name} summary"},
        "state": state,
        "activeAt": active_at or "2026-12-09T10:30:00Z",
        "value": "1e+00",
    }


def payload(*alerts: dict) -> dict:
    return {"status": "success", "data": {"alerts": list(alerts)}}


def test_parse_time_handles_nanoseconds_and_unset_values() -> None:
    assert parse_time("2026-12-09T10:30:00.123456789Z") == datetime(
        2026, 12, 9, 10, 30, 0, 123456, tzinfo=UTC
    )
    assert parse_time("0001-01-01T00:00:00Z") is None
    assert parse_time("garbage") is None
    assert parse_time(None) is None


def test_alerts_are_sorted_firing_first_then_severity() -> None:
    alerts = parse_alerts(
        payload(
            alert("Zebra", "pending", "critical"),
            alert("Beta", "firing", "warning"),
            alert("Alpha", "firing", "critical"),
        )
    )
    assert [a.name for a in alerts] == ["Alpha", "Beta", "Zebra"]
    assert any_firing(alerts)


def test_pending_only_is_not_firing() -> None:
    assert not any_firing(parse_alerts(payload(alert("Soon", "pending"))))


def test_render_table_and_json_payload() -> None:
    alerts = parse_alerts(payload(alert("AppDown", "firing", "critical")))
    text = render_alerts(alerts, NOW)
    assert "AppDown" in text
    assert "critical" in text
    assert "1h 30m" in text
    assert "1 firing, 0 pending" in text
    data = alerts_payload(alerts, NOW)
    assert data["ok"] is False
    assert data["alerts"][0]["age_seconds"] == 5400


def test_no_alerts() -> None:
    assert render_alerts([], NOW) == "No active alerts."
    assert alerts_payload([], NOW) == {"ok": True, "alerts": []}


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "error"},
        {"status": "success"},
        {"status": "success", "data": []},
        [],
        None,
    ],
)
def test_unexpected_payload_raises(bad: object) -> None:
    with pytest.raises(OpsctlError):
        parse_alerts(bad)


def test_fetch_alerts_http_failure() -> None:
    with respx.mock() as mock, httpx.Client() as client:
        mock.get(URL).mock(return_value=httpx.Response(500))
        with pytest.raises(OpsctlError, match="HTTP 500"):
            fetch_alerts(client, "http://127.0.0.1:9090", 5)


def test_fetch_alerts_ok() -> None:
    with respx.mock() as mock, httpx.Client() as client:
        mock.get(URL).mock(
            return_value=httpx.Response(200, json=payload(alert("A", "firing")))
        )
        assert fetch_alerts(client, "http://127.0.0.1:9090", 5)[0].name == "A"


# ---- CLI ---------------------------------------------------------------------


def test_cli_no_alerts_exit_0() -> None:
    with respx.mock() as mock:
        mock.get(URL).mock(return_value=httpx.Response(200, json=payload()))
        result = runner.invoke(cli.app, ["alerts"])
    assert result.exit_code == 0
    assert "No active alerts." in result.output


def test_cli_firing_alert_exit_1_json() -> None:
    with respx.mock() as mock:
        mock.get(URL).mock(
            return_value=httpx.Response(
                200, json=payload(alert("HighErrorRate", "firing"))
            )
        )
        result = runner.invoke(cli.app, ["alerts", "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["ok"] is False
    assert data["alerts"][0]["name"] == "HighErrorRate"


def test_cli_pending_alert_exit_0() -> None:
    with respx.mock() as mock:
        mock.get(URL).mock(
            return_value=httpx.Response(200, json=payload(alert("Soon", "pending")))
        )
        result = runner.invoke(cli.app, ["alerts"])
    assert result.exit_code == 0
    assert "0 firing, 1 pending" in result.output


def test_cli_prometheus_down_exit_1() -> None:
    with respx.mock() as mock:
        mock.get(URL).mock(side_effect=httpx.ConnectError("refused"))
        result = runner.invoke(cli.app, ["alerts"])
    assert result.exit_code == 1
    assert "connection failed" in result.output
