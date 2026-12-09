"""Tiny fakes shared by the tests (no real Docker or network needed)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeContainer:
    name: str
    status: str = "running"
    health: str | None = "healthy"
    service: str = "app"
    labels: dict[str, str] = field(default_factory=dict)
    attrs: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.labels = {"com.docker.compose.service": self.service}
        self.attrs = {
            "State": {"Health": {"Status": self.health}}
            if self.health
            else {"Status": self.status}
        }


class FakeDockerClient:
    """Mimics `docker.DockerClient().containers.list(...)`."""

    def __init__(
        self,
        containers: list[FakeContainer] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._containers = containers or []
        self._error = error
        self.containers = self
        self.filters_seen: list[dict[str, Any]] = []

    def list(
        self, all: bool = False, filters: dict[str, Any] | None = None
    ) -> list[FakeContainer]:
        self.filters_seen.append(filters or {})
        if self._error:
            raise self._error
        return self._containers


def healthy_stack() -> FakeDockerClient:
    return FakeDockerClient(
        [
            FakeContainer("infrapulse-app", service="app"),
            FakeContainer("infrapulse-grafana", service="grafana"),
            FakeContainer("infrapulse-node-exporter", service="node-exporter"),
            FakeContainer("infrapulse-prometheus", service="prometheus"),
        ]
    )
