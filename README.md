# InfraPulse

A self-healing, monitored web service on AWS: Terraform, Ansible, Docker, Prometheus/Grafana, Bash, a Python ops CLI and GitHub Actions CI/CD.

> **Status:** work in progress.

## Run locally

Requires Docker with Compose v2 and `make` (Linux or WSL2).

```bash
cp .env.example .env        # then set GRAFANA_ADMIN_PASSWORD in .env
make up                     # build and start app, Prometheus, node-exporter, Grafana
make traffic                # ~2 minutes of demo requests so dashboards have data
make logs                   # follow logs (Ctrl+C to stop)
make down                   # stop the stack (data volumes are kept)
```

| Service    | URL                     |
|------------|-------------------------|
| API        | http://localhost:8000   |
| Prometheus | http://localhost:9090   |
| Grafana    | http://localhost:3000   (user `admin`, password from `.env`) |
