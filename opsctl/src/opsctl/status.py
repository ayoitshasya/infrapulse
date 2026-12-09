"""`opsctl status`: are the app, Prometheus, Grafana and the containers healthy?"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from opsctl.config import Settings
from opsctl.errors import OpsctlError
from opsctl.output import render_table
from opsctl.web import get_json, get_response

COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
COMPOSE_SERVICE_LABEL = "com.docker.compose.service"


@dataclass(frozen=True)
class EndpointResult:
    name: str
    url: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class ContainerInfo:
    name: str
    service: str
    state: str
    health: str  # "healthy", "unhealthy", "starting" or "none" (no healthcheck)

    @property
    def ok(self) -> bool:
        return self.state == "running" and self.health in ("healthy", "none")


@dataclass
class StatusReport:
    endpoints: list[EndpointResult] = field(default_factory=list)
    containers: list[ContainerInfo] = field(default_factory=list)
    docker_error: str | None = None

    @property
    def ok(self) -> bool:
        return (
            all(e.ok for e in self.endpoints)
            and self.docker_error is None
            and bool(self.containers)
            and all(c.ok for c in self.containers)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "endpoints": [asdict(e) for e in self.endpoints],
            "containers": [{**asdict(c), "ok": c.ok} for c in self.containers],
            "docker_error": self.docker_error,
        }


def check_endpoint(
    client: httpx.Client, name: str, url: str, timeout: float, *, grafana: bool = False
) -> EndpointResult:
    """GET one health URL. Grafana must also report its database as ok."""
    try:
        if grafana:
            body = get_json(client, url, timeout)
            if not isinstance(body, dict) or body.get("database") != "ok":
                return EndpointResult(name, url, False, "database not ok")
        else:
            get_response(client, url, timeout)
    except OpsctlError as err:
        reason = str(err).removeprefix(f"{url}: ")
        return EndpointResult(name, url, False, reason)
    return EndpointResult(name, url, True, "ok")


def list_containers(docker_client: Any, project: str) -> list[ContainerInfo]:
    """Containers of one compose project (running or not) with state and health."""
    found = docker_client.containers.list(
        all=True, filters={"label": f"{COMPOSE_PROJECT_LABEL}={project}"}
    )
    containers = []
    for container in found:
        health = container.attrs.get("State", {}).get("Health", {}).get("Status")
        containers.append(
            ContainerInfo(
                name=container.name,
                service=container.labels.get(COMPOSE_SERVICE_LABEL, "-"),
                state=container.status,
                health=health or "none",
            )
        )
    return sorted(containers, key=lambda c: c.name)


def collect_status(
    settings: Settings, http_client: httpx.Client, docker_client: Any
) -> StatusReport:
    """Run every check. Never raises for a failing service: failures are data."""
    timeout = settings.http_timeout
    report = StatusReport(
        endpoints=[
            check_endpoint(http_client, "app", f"{settings.app_url}/health", timeout),
            check_endpoint(
                http_client,
                "prometheus",
                f"{settings.prometheus_url}/-/ready",
                timeout,
            ),
            check_endpoint(
                http_client,
                "grafana",
                f"{settings.grafana_url}/api/health",
                timeout,
                grafana=True,
            ),
        ]
    )
    try:
        report.containers = list_containers(docker_client, settings.compose_project)
    except Exception as err:  # docker SDK raises several unrelated error types
        report.docker_error = (
            f"cannot read containers ({type(err).__name__}); "
            "is Docker running and is /var/run/docker.sock readable by you?"
        )
        return report
    if not report.containers:
        report.docker_error = (
            f"no containers found for compose project {settings.compose_project!r}"
        )
    return report


def render_status(report: StatusReport) -> str:
    endpoint_rows = [
        {"service": e.name, "status": "OK" if e.ok else "FAIL", "detail": e.detail}
        for e in report.endpoints
    ]
    container_rows = [
        {
            "container": c.name,
            "state": c.state,
            "health": c.health,
            "status": "OK" if c.ok else "FAIL",
        }
        for c in report.containers
    ]
    parts = ["ENDPOINTS", render_table(["service", "status", "detail"], endpoint_rows)]
    parts += ["", "CONTAINERS"]
    if report.docker_error:
        parts.append(f"FAIL  {report.docker_error}")
    if container_rows:
        parts.append(
            render_table(["container", "state", "health", "status"], container_rows)
        )
    parts += ["", "RESULT: " + ("healthy" if report.ok else "UNHEALTHY")]
    return "\n".join(parts)
