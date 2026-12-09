# InfraPulse

[![CI](https://github.com/ayoitshasya/infrapulse/actions/workflows/ci.yml/badge.svg)](https://github.com/ayoitshasya/infrapulse/actions/workflows/ci.yml)

InfraPulse is a small FastAPI service with monitoring, plus the infrastructure code and tooling an operations team would
use to run it: Terraform for the AWS resources, Ansible to configure the server, Docker Compose with Prometheus and Grafana,
Bash scripts for health checks and backups, a Python command line tool called `opsctl`, and GitHub Actions for CI and
image publishing. I built it to practise the whole path from code to a monitored, backed up server, and to be honest
about which parts have actually been run.

**Nothing in this repository is deployed to AWS.** The Terraform and Ansible code has been formatted, validated and linted, but never
applied to a real account. The local Docker Compose stack is the part that runs.

## Status

| Component | State | Evidence |
|-----------|-------|----------|
| FastAPI app, Prometheus, node exporter, Grafana | Runs locally (Docker Compose) | `make up`; screenshots below |
| Bash ops scripts (health check, backup, restore, cleanup) | Runs locally (Docker Compose) | `scripts/test_scripts.sh` uses a fake `aws`; shellcheck runs in CI |
| App tests | Tested in CI | `make lint test` (9 tests), `app` job in CI |
| `opsctl` CLI | Tested in CI | `make lint-opsctl test-opsctl` (174 tests, AWS faked with moto), `opsctl` job on Python 3.12 and 3.14 |
| Container image: build, smoke test, Trivy scan, publish to GHCR | Tested in CI | `docker` and `publish` jobs; the package is on GHCR |
| Terraform (VPC, subnet, security group, EC2, IAM, S3) | Validated only (fmt, validate, never applied) | `terraform` job in CI |
| Ansible (Docker, app, monitoring, cron jobs) | Validated only (syntax check, ansible-lint, yamllint, never applied) | `ansible` job in CI |
| Deploy workflow (`deploy.yml`) | Untested | No server exists; it has never run |

## Architecture

```mermaid
flowchart LR
    subgraph local["Runs locally today: Docker Compose"]
        app["app (FastAPI)"] -->|"/metrics"| prom["Prometheus"]
        node["node exporter"] --> prom
        prom --> graf["Grafana"]
    end
    subgraph target["AWS target: code written, not applied"]
        direction TB
        vpc["VPC and public subnet"]
        sg["Security group<br/>(one allowed IP)"]
        ec2["EC2 t3.micro<br/>runs the same containers<br/>plus cron scripts"]
        prof["Instance profile"]
        s3[("S3 backup bucket")]
        vpc --> sg --> ec2
        ec2 -.-> prof -.-> s3
    end
    local -. "same compose file" .-> target
```

Design decisions and trade-offs are in [docs/architecture.md](docs/architecture.md), including the CI/CD flow.

## Screenshots

All three come from the local stack or from GitHub, not from AWS.

![Grafana dashboard with request rate, latency, error rate, CPU, memory and disk](docs/images/grafana-dashboard.png)

*The Grafana dashboard on the local Docker Compose stack, after running the demo traffic script.*

![Prometheus alerts page with AppDown firing](docs/images/prometheus-alert-firing.png)

*The `AppDown` alert in the firing state on the local stack.*

![GitHub Actions run with all jobs passing](docs/images/ci-green.png)

*A green CI run on `main`: seven check jobs (opsctl runs on two Python versions) and the publish job.*

## Repository map

| Path | What is in it |
|------|---------------|
| `app/` | FastAPI app (`main.py`), its tests, `Dockerfile` |
| `monitoring/` | Prometheus config and alert rules, Grafana provisioning and dashboard |
| `docker-compose.yml` | The local stack: app, Prometheus, node exporter, Grafana |
| `terraform/` | VPC, subnet, security group, EC2, IAM role, S3 backup bucket. See `terraform/README.md` |
| `ansible/` | Roles `docker`, `app`, `monitoring`, `ops`. See `ansible/README.md` |
| `scripts/` | `healthcheck.sh`, `backup.sh`, `restore.sh`, `cleanup.sh`, `traffic.sh`, `test_scripts.sh` |
| `opsctl/` | The Python CLI. See `opsctl/README.md` |
| `.github/workflows/` | `ci.yml` (checks and publish), `deploy.yml` (manual, untested). See its README |
| `docs/` | `architecture.md`, `RUNBOOK.md` (real deployment guide), screenshots |
| `Makefile` | Shortcuts for everything above; `make help` lists them |

## Quick start (local)

Requires Docker with Compose v2 and `make` on Linux or WSL2.

```bash
cp .env.example .env        # then set GRAFANA_ADMIN_PASSWORD in .env
make up                     # build and start the four services, wait until healthy
make traffic                # about two minutes of demo requests so the dashboard has data
make down                   # stop the stack (data volumes are kept)
```

| Service | URL |
|---------|-----|
| API | http://localhost:8000 |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 (user `admin`, password from `.env`) |

Developer checks:

```bash
make install                # app virtual environment
make lint test              # ruff and pytest for the app
make lint-scripts           # shellcheck over the scripts
make opsctl-install         # opsctl virtual environment
make lint-opsctl test-opsctl
```

## Ops scripts

Bash scripts in `scripts/`, each with `--help`, exit codes 0 ok, 1 failure, 2 usage error, and a lock so a script never
runs twice at once. `healthcheck.sh --heal` restarts the app if its health check fails (at most once every five minutes),
`backup.sh` archives the Grafana volume and monitoring config to S3, `restore.sh` restores one (needs `--yes`), and
`cleanup.sh` removes old dangling images and build cache and never touches volumes. The Ansible `ops` role would
schedule them with cron on the server. That has not happened anywhere yet.

## opsctl

A Python command line tool for day to day operations: `status`, `alerts`, `metrics`, `backups list|check`, `s3 audit`,
`ec2 status|start|stop`, and `inventory sync`. Every command has `--json`. Exit codes are 0 ok, 1 check failed, 2 usage or
configuration error.

```bash
.venv-opsctl/bin/opsctl status      # after: make opsctl-install
.venv-opsctl/bin/opsctl alerts
.venv-opsctl/bin/opsctl metrics
```

`status`, `alerts` and `metrics` were run against the local stack. The AWS commands (`backups`, `s3`, `ec2`,
`inventory`) were only tested against moto and have never talked to real AWS. Details, configuration and the minimal
operator IAM policy are in [opsctl/README.md](opsctl/README.md).

## CI/CD

`ci.yml` runs seven independent jobs on every push and pull request: app, opsctl (Python 3.12 and 3.14), scripts
(shellcheck), terraform (fmt, validate), ansible (syntax check, ansible-lint, yamllint), monitoring (compose config and
promtool) and docker (build, smoke test, Trivy). On pushes to `main` and `v*` tags, a publish job pushes the image to
`ghcr.io/ayoitshasya/infrapulse-app` after all checks pass. Actions are pinned to commit SHAs. `deploy.yml` is a manual,
approval gated deploy over SSH. **It is untested**, because no server exists. See
[.github/workflows/README.md](.github/workflows/README.md).

One open Dependabot pull request (Python 3.13 base image) is intentionally left red: the Trivy scan finds fixed
HIGH vulnerabilities in the pip that ships with that base image.

## What I would do next

- Add Alertmanager so alerts reach a person instead of only showing in the Prometheus UI.
- Move Terraform state to a remote S3 backend with locking.
- Use a multi stage image build so the runtime image does not contain pip.
- Replace the SSH key in the deploy workflow with OIDC and a short lived role.
- Add TLS, with a reverse proxy and a certificate, instead of plain HTTP behind an IP allow list.
- Deploy for real by following [docs/RUNBOOK.md](docs/RUNBOOK.md), then update the status table above.

## Documentation

- [docs/architecture.md](docs/architecture.md): decisions, trade-offs and diagrams
- [docs/RUNBOOK.md](docs/RUNBOOK.md): step by step real deployment and teardown
- [terraform/README.md](terraform/README.md), [ansible/README.md](ansible/README.md), [opsctl/README.md](opsctl/README.md)

## License

MIT. See [LICENSE](LICENSE).
