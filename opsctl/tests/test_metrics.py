import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from opsctl import cli
from opsctl.errors import ConfigError, OpsctlError
from opsctl.metrics import (
    build_queries,
    collect_metrics,
    parse_vector,
    render_metrics,
    validate_window,
)

QUERY_URL = "http://127.0.0.1:9090/api/v1/query"
runner = CliRunner()


def vector(*items: tuple[str, str]) -> dict:
    return {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"endpoint": ep} if ep else {}, "value": [1.0, val]}
                for ep, val in items
            ],
        },
    }


def mock_prometheus(mock: respx.MockRouter, rate, p95, errors, overall) -> None:
    """Answer each of the four queries by recognising its text."""

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        if "histogram_quantile" in query:
            body = p95
        elif query.startswith("100 * sum by"):
            body = errors
        elif query.startswith("100 * sum("):
            body = overall
        else:
            body = rate
        return httpx.Response(200, json=body)

    mock.get(QUERY_URL).mock(side_effect=handler)


def normal_data() -> tuple:
    return (
        vector(("/api/items", "2.5"), ("/api/slow", "0.4"), ("/api/error", "0.5")),
        vector(("/api/items", "0.012"), ("/api/slow", "0.95"), ("/api/error", "NaN")),
        vector(("/api/error", "100")),  # only endpoints with 5xx appear
        vector(("", "14.285714")),
    )


def test_queries_match_the_dashboard_logic() -> None:
    q = build_queries("5m")
    assert 'endpoint!~"/metrics|/health"' in q["rate"]
    assert q["p95"].startswith("histogram_quantile(0.95, sum by (le, endpoint)")
    assert 'status_code=~"5.."' in q["errors"]
    # identical to the dashboard's overall error-rate expression
    assert q["overall_errors"] == (
        '100 * sum(rate(http_requests_total{job="infrapulse-app", '
        'endpoint!~"/metrics|/health", status_code=~"5.."}[5m])) / '
        'sum(rate(http_requests_total{job="infrapulse-app", '
        'endpoint!~"/metrics|/health"}[5m]))'
    )


@pytest.mark.parametrize(
    "bad", ["", "5", "m", "5 m", "5m; drop", "0m", "-5m", "5x", 'm"}']
)
def test_invalid_windows_are_rejected(bad: str) -> None:
    with pytest.raises(ConfigError):
        validate_window(bad)


@pytest.mark.parametrize("good", ["30s", "5m", "1h", "7d"])
def test_valid_windows(good: str) -> None:
    assert validate_window(good) == good


def test_collect_merges_queries_per_endpoint() -> None:
    with respx.mock() as mock, httpx.Client() as client:
        mock_prometheus(mock, *normal_data())
        rows, overall = collect_metrics(client, "http://127.0.0.1:9090", 5)
    by_name = {r.endpoint: r for r in rows}
    assert [r.endpoint for r in rows] == ["/api/error", "/api/items", "/api/slow"]
    assert by_name["/api/items"].requests_per_second == 2.5
    assert by_name["/api/items"].p95_seconds == 0.012
    # traffic but no 5xx series -> 0%, not missing
    assert by_name["/api/items"].error_percent == 0.0
    assert by_name["/api/error"].error_percent == 100.0
    # NaN (no latency samples) becomes None
    assert by_name["/api/error"].p95_seconds is None
    assert overall == pytest.approx(14.285714)


def test_render_table() -> None:
    with respx.mock() as mock, httpx.Client() as client:
        mock_prometheus(mock, *normal_data())
        rows, overall = collect_metrics(client, "http://127.0.0.1:9090", 5)
    text = render_metrics(rows, overall, "5m")
    assert "/api/items" in text
    assert "12.0" in text  # 0.012 s -> 12.0 ms
    assert "overall 5xx error rate: 14.3%" in text


def test_no_traffic_message() -> None:
    empty = vector()
    with respx.mock() as mock, httpx.Client() as client:
        mock_prometheus(mock, empty, empty, empty, empty)
        rows, overall = collect_metrics(client, "http://127.0.0.1:9090", 5)
    assert rows == []
    assert overall is None
    assert "No request traffic" in render_metrics(rows, overall, "5m")


@pytest.mark.parametrize(
    "bad", [{"status": "error", "error": "boom"}, {"status": "success"}, [], None]
)
def test_bad_payloads(bad: object) -> None:
    with pytest.raises(OpsctlError):
        parse_vector(bad)


def test_prometheus_error_status_is_reported() -> None:
    with respx.mock() as mock, httpx.Client() as client:
        mock.get(QUERY_URL).mock(
            return_value=httpx.Response(400, json={"status": "error"})
        )
        with pytest.raises(OpsctlError, match="HTTP 400"):
            collect_metrics(client, "http://127.0.0.1:9090", 5)


# ---- CLI ---------------------------------------------------------------------


def test_cli_metrics_json() -> None:
    with respx.mock() as mock:
        mock_prometheus(mock, *normal_data())
        result = runner.invoke(cli.app, ["metrics", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["window"] == "5m"
    assert data["endpoints"][1]["endpoint"] == "/api/items"
    assert data["endpoints"][1]["error_percent"] == 0.0


def test_cli_metrics_table_and_window_option() -> None:
    with respx.mock() as mock:
        mock_prometheus(mock, *normal_data())
        result = runner.invoke(cli.app, ["metrics", "--window", "1h"])
    assert result.exit_code == 0
    assert "(window 1h)" in result.output


def test_cli_invalid_window_exit_2() -> None:
    result = runner.invoke(cli.app, ["metrics", "--window", "bogus"])
    assert result.exit_code == 2
    assert "invalid --window" in result.output


def test_cli_prometheus_down_exit_1() -> None:
    with respx.mock() as mock:
        mock.get(QUERY_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
        result = runner.invoke(cli.app, ["metrics"])
    assert result.exit_code == 1
    assert "timed out" in result.output
