import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from opsctl import cli
from opsctl.config import Settings
from opsctl.status import (
    check_endpoint,
    collect_status,
    list_containers,
    render_status,
)
from tests.fakes import FakeContainer, FakeDockerClient, healthy_stack

SETTINGS = Settings.from_env({})
runner = CliRunner()


def mock_services(
    mock: respx.MockRouter,
    app: int | Exception = 200,
    prom: int | Exception = 200,
    grafana: dict | int | Exception | None = None,
) -> None:
    grafana = {"database": "ok"} if grafana is None else grafana

    def route(url: str, value: object) -> None:
        if isinstance(value, Exception):
            mock.get(url).mock(side_effect=value)
        elif isinstance(value, dict):
            mock.get(url).mock(return_value=httpx.Response(200, json=value))
        else:
            mock.get(url).mock(return_value=httpx.Response(value))

    route("http://127.0.0.1:8000/health", app)
    route("http://127.0.0.1:9090/-/ready", prom)
    route("http://127.0.0.1:3000/api/health", grafana)


def run_collect(docker_client: FakeDockerClient):
    with httpx.Client() as client:
        return collect_status(SETTINGS, client, docker_client)


def test_everything_healthy() -> None:
    with respx.mock() as mock:
        mock_services(mock)
        report = run_collect(healthy_stack())
    assert report.ok
    assert [e.name for e in report.endpoints] == ["app", "prometheus", "grafana"]
    assert len(report.containers) == 4
    assert "RESULT: healthy" in render_status(report)


@pytest.mark.parametrize(
    ("kwargs", "failing", "detail"),
    [
        ({"app": 500}, "app", "HTTP 500"),
        ({"prom": 503}, "prometheus", "HTTP 503"),
        ({"app": httpx.ConnectError("refused")}, "app", "connection failed"),
        ({"prom": httpx.ConnectTimeout("slow")}, "prometheus", "timed out after 5s"),
        ({"grafana": {"database": "failing"}}, "grafana", "database not ok"),
        ({"grafana": 502}, "grafana", "HTTP 502"),
    ],
)
def test_endpoint_failures(kwargs: dict, failing: str, detail: str) -> None:
    with respx.mock() as mock:
        mock_services(mock, **kwargs)
        report = run_collect(healthy_stack())
    assert not report.ok
    bad = [e for e in report.endpoints if not e.ok]
    assert [e.name for e in bad] == [failing]
    assert detail in bad[0].detail


def test_grafana_non_json_body_is_a_failure() -> None:
    with respx.mock() as mock:
        mock_services(mock)
        mock.get("http://127.0.0.1:3000/api/health").mock(
            return_value=httpx.Response(200, text="<html>")
        )
        report = run_collect(healthy_stack())
    grafana = report.endpoints[2]
    assert not grafana.ok
    assert "not valid JSON" in grafana.detail


@pytest.mark.parametrize(
    ("container", "expected_ok"),
    [
        (FakeContainer("a", "running", "healthy"), True),
        (FakeContainer("a", "running", None), True),  # no healthcheck defined
        (FakeContainer("a", "running", "unhealthy"), False),
        (FakeContainer("a", "running", "starting"), False),
        (FakeContainer("a", "exited", None), False),
    ],
)
def test_container_health_rules(container: FakeContainer, expected_ok: bool) -> None:
    info = list_containers(FakeDockerClient([container]), "infrapulse")[0]
    assert info.ok is expected_ok


def test_unhealthy_container_fails_the_report() -> None:
    docker_client = healthy_stack()
    docker_client._containers[1] = FakeContainer(
        "infrapulse-grafana", "running", "unhealthy"
    )
    with respx.mock() as mock:
        mock_services(mock)
        report = run_collect(docker_client)
    assert not report.ok
    assert "UNHEALTHY" in render_status(report)


def test_docker_unreachable_is_reported_not_raised() -> None:
    with respx.mock() as mock:
        mock_services(mock)
        report = run_collect(FakeDockerClient(error=PermissionError("denied")))
    assert not report.ok
    assert "docker.sock" in (report.docker_error or "")
    assert "PermissionError" in (report.docker_error or "")


def test_no_containers_for_project_fails() -> None:
    with respx.mock() as mock:
        mock_services(mock)
        report = run_collect(FakeDockerClient([]))
    assert not report.ok
    assert "no containers found" in (report.docker_error or "")


def test_compose_project_filter_is_used() -> None:
    docker_client = healthy_stack()
    list_containers(docker_client, "myproject")
    assert docker_client.filters_seen == [
        {"label": "com.docker.compose.project=myproject"}
    ]


def test_every_http_call_carries_the_timeout() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        check_endpoint(client, "app", "http://x/health", timeout=2.5)
    assert seen == [{"connect": 2.5, "read": 2.5, "write": 2.5, "pool": 2.5}]


# ---- CLI layer: exit codes and --json --------------------------------------


def test_cli_status_healthy_exit_0(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "make_docker_client", lambda settings: healthy_stack())
    with respx.mock() as mock:
        mock_services(mock)
        result = runner.invoke(cli.app, ["status"])
    assert result.exit_code == 0, result.output
    assert "infrapulse-app" in result.output
    assert "RESULT: healthy" in result.output


def test_cli_status_unhealthy_exit_1_and_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "make_docker_client", lambda settings: healthy_stack())
    with respx.mock() as mock:
        mock_services(mock, app=500)
        result = runner.invoke(cli.app, ["status", "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["ok"] is False
    assert data["endpoints"][0] == {
        "name": "app",
        "url": "http://127.0.0.1:8000/health",
        "ok": False,
        "detail": "HTTP 500",
    }
    assert len(data["containers"]) == 4


def test_cli_status_bad_config_exit_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSCTL_APP_URL", "not-a-url")
    result = runner.invoke(cli.app, ["status"])
    assert result.exit_code == 2
    assert "OPSCTL_APP_URL" in result.output
