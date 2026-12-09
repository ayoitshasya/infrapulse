"""Tests for the InfraPulse FastAPI service."""

import json

import main


def test_health_returns_ok_and_uptime(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["uptime_seconds"] >= 0


def test_metrics_exposes_custom_metric_names(client):
    client.get("/api/items")  # generate at least one sample
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    for name in (
        "http_requests_total",
        "http_request_duration_seconds",
        "http_errors_total",
    ):
        assert name in resp.text


def test_metrics_use_route_template_label(client):
    client.get("/api/items")
    text = client.get("/metrics").text
    assert 'endpoint="/api/items"' in text


def test_items_returns_list(client):
    resp = client.get("/api/items")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == len(body["items"]) > 0
    assert {"id", "name", "role"} <= body["items"][0].keys()


def test_slow_endpoint(client, monkeypatch):
    # Patch the delay to the minimum so the test suite stays fast.
    monkeypatch.setattr(main.random, "uniform", lambda a, b: 0.1)
    resp = client.get("/api/slow")
    assert resp.status_code == 200
    assert resp.json()["delay_seconds"] == 0.1


def test_error_endpoint_fails_when_random_below_rate(client, monkeypatch):
    monkeypatch.setattr(main.random, "random", lambda: 0.0)
    before = main.ERROR_COUNT.labels("GET", "/api/error", "500")._value.get()
    resp = client.get("/api/error")
    assert resp.status_code == 500
    assert resp.json()["detail"] == "simulated failure"
    after = main.ERROR_COUNT.labels("GET", "/api/error", "500")._value.get()
    assert after == before + 1


def test_error_endpoint_succeeds_when_random_above_rate(client, monkeypatch):
    monkeypatch.setattr(main.random, "random", lambda: 0.99)
    resp = client.get("/api/error")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_unknown_path_is_404_with_fixed_label(client):
    resp = client.get("/does-not-exist")
    assert resp.status_code == 404
    assert 'endpoint="unmatched"' in client.get("/metrics").text


def test_logs_are_valid_json_lines(client, log_path):
    client.get("/health")
    for handler in main.logger.handlers:
        handler.flush()
    lines = log_path.read_text().strip().splitlines()
    assert lines, "expected at least one log line"
    for line in lines:
        entry = json.loads(line)  # raises if any line is not valid JSON
        for key in ("timestamp", "level", "method", "path", "status", "latency_ms"):
            assert key in entry
    assert json.loads(lines[-1])["path"] == "/health"
