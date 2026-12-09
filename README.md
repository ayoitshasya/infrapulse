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

## Ops scripts

Bash scripts in `scripts/` (shared helpers in `scripts/lib/common.sh`). Every script has `--help`,
exit codes 0 = ok / 1 = failure / 2 = usage error, and uses a lock so it never runs twice at once.

| Script | What it does |
|--------|--------------|
| `healthcheck.sh [--heal]` | Checks app, Prometheus, Grafana, disk, memory. `--heal` restarts the app (max once per 5 min). |
| `backup.sh [--dry-run]` | Archives the Grafana volume and monitoring config, verifies it, uploads to S3. Never includes `.env`. |
| `restore.sh --list / --backup NAME --yes` | Lists or restores a backup into the Grafana volume. Needs `--yes`; `--dry-run` previews. |
| `cleanup.sh --dry-run / --yes` | Removes old dangling images and build cache. Never touches volumes. |
| `test_scripts.sh` | Local proof of all of the above using a fake `aws` (no AWS calls). |

```bash
make lint-scripts           # shellcheck on every script
make test-scripts           # needs the stack up; briefly stops the app and heals it
```

Cron schedule on the server (set up by the Ansible `ops` role, UTC, logs in `/var/log/infrapulse/`):

| Job | When |
|-----|------|
| `healthcheck.sh --heal` | every 5 minutes |
| `backup.sh` | daily at 02:00 |
| `cleanup.sh --yes` | Sundays at 03:30 |

Nothing is deployed yet: the scripts were tested locally only, and the cron jobs exist only as Ansible code.

## opsctl

A Python command line tool in `opsctl/` for day-to-day operations: `status`, `alerts`, `metrics`,
`backups list|check`, `s3 audit`, `ec2 status|start|stop` and `inventory sync`. Every command has
`--json`, and exit codes are 0 ok, 1 check failed, 2 usage or config error.

```bash
make opsctl-install         # creates .venv-opsctl and installs the tool
.venv-opsctl/bin/opsctl status
.venv-opsctl/bin/opsctl alerts
.venv-opsctl/bin/opsctl metrics
make lint-opsctl            # ruff
make test-opsctl            # pytest with moto (fake AWS), never touches real AWS
```

The AWS commands (`backups`, `s3`, `ec2`, `inventory`) have only been tested against moto. Nothing is
deployed. See [opsctl/README.md](opsctl/README.md) for configuration, every command and the
minimal IAM policy for the human operator.
