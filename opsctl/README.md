# opsctl

A small command line tool for operating InfraPulse: service status, alerts, metrics,
backup checks, an S3 bucket audit, EC2 start/stop and Ansible inventory sync.

**Status:** written and tested only against fakes (moto for AWS, mocked HTTP and Docker).
Nothing here has been run against a real AWS account, and nothing is deployed.

## Install

From the repository root (Linux or WSL, Python 3.12 or newer):

```bash
make opsctl-install                 # creates .venv-opsctl and installs opsctl with dev tools
.venv-opsctl/bin/opsctl --help      # or: .venv-opsctl/bin/python -m opsctl --help
```

Optional: `source .venv-opsctl/bin/activate` so you can type just `opsctl`.

Developer commands: `make lint-opsctl` (ruff) and `make test-opsctl` (pytest, no real AWS).

## Configuration

All settings are environment variables. The defaults match the local docker compose stack,
so `opsctl status` works with no setup.

| Variable | Default | Meaning |
|----------|---------|---------|
| `OPSCTL_APP_URL` | `http://127.0.0.1:8000` | The FastAPI app |
| `OPSCTL_PROMETHEUS_URL` | `http://127.0.0.1:9090` | Prometheus |
| `OPSCTL_GRAFANA_URL` | `http://127.0.0.1:3000` | Grafana (health endpoint, no password needed) |
| `OPSCTL_BUCKET` | none | S3 backup bucket name (needed by `backups` and `s3`) |
| `OPSCTL_REGION` | `ap-south-1` | AWS region for S3 and EC2 calls |
| `OPSCTL_HTTP_TIMEOUT` | `5` | Seconds, applied to every HTTP and AWS call |
| `OPSCTL_COMPOSE_PROJECT` | `infrapulse` | Docker compose project whose containers `status` lists |
| `OPSCTL_BACKUP_PREFIX` | `backups/` | Key prefix of the backups in the bucket |
| `OPSCTL_BACKUP_MAX_AGE_HOURS` | `26` | `backups check` fails if the newest backup is older |
| `OPSCTL_PROJECT_TAG` | `infrapulse` | Value of the `Project` tag that marks managed EC2 instances |
| `OPSCTL_INVENTORY_DIR` | `ansible/inventory` | Folder with `hosts.ini.example` (run from the repo root) |

**Credentials:** opsctl never stores, reads or prints AWS credentials or the Grafana password.
boto3 finds credentials itself in its standard order: environment variables, `AWS_PROFILE`,
SSO login, then an instance role. If none are found, AWS commands exit with code 2.

## Exit codes and output

| Code | Meaning |
|------|---------|
| 0 | OK |
| 1 | A check failed, something is unhealthy or firing, or an operation could not complete |
| 2 | Usage or configuration error (bad value, missing setting, refused unsafe request) |

Every command prints a readable table by default and JSON with `--json`
(always an object with an `ok` field), for scripts and CI.

## Commands

### `opsctl status`
Checks the app (`/health`), Prometheus (`/-/ready`) and Grafana (`/api/health`, database must be ok),
and lists the compose containers with state and health. Exit 1 if anything is unhealthy,
including when Docker cannot be read (for example no permission on `/var/run/docker.sock`).

```
$ opsctl status
ENDPOINTS
SERVICE     STATUS  DETAIL
----------  ------  ------
app         OK      ok
prometheus  OK      ok
grafana     OK      ok

CONTAINERS
CONTAINER                 STATE    HEALTH   STATUS
------------------------  -------  -------  ------
infrapulse-app            running  healthy  OK
...
RESULT: healthy
```

### `opsctl alerts`
Active alerts from Prometheus: name, severity, state, since when. Exit 1 if any alert is
**firing** (pending alerts are shown but do not fail).

### `opsctl metrics [--window 5m]`
Request rate, p95 latency and 5xx error rate per endpoint, using the same PromQL as the Grafana
dashboard (`/metrics` and `/health` excluded), plus the overall error rate.

```
$ opsctl metrics --window 1m
ENDPOINT    REQ PER S  P95 MS  ERROR PCT
----------  ---------  ------  ---------
/api/error  0.16       4.8     21.1
/api/items  0.28       4.8     0.0
/api/slow   0.30       1451.3  0.0

overall 5xx error rate: 4.6%  (window 1m)
```

### `opsctl backups list [--limit N]` and `opsctl backups check [--max-age-hours H]`
`list` shows the objects under `backups/` with size and age, newest first (paginated, so more than
1000 objects is fine). `check` exits 1 if the newest backup is older than the limit, or if there are none.

```
$ opsctl backups check
OK: newest backup infrapulse-backup-20261209T020000Z.tar.gz is 3h 12m old (limit 26h)
```

### `opsctl s3 audit`
Reports PASS or FAIL for: versioning enabled, default encryption, all four public access block
settings, an enabled lifecycle expiry rule, and a policy that denies non-HTTPS requests.
Exit 1 if any check fails. A setting the operator is not allowed to read counts as a failure.

```
$ opsctl s3 audit
Audit of s3://infrapulse-backups-audit
CHECK                RESULT  DETAIL
-------------------  ------  -------------------------------------------------------
versioning           PASS    status Enabled
encryption           PASS    default algorithm ['AES256']
public_access_block  PASS    all 4 settings enabled
lifecycle_expiry     PASS    rule 'expire-old-backups' expires objects after 30 days
https_only_policy    PASS    denies requests without TLS

all checks passed
```

### `opsctl ec2 status | start | stop`
Works **only** on instances tagged `Project=infrapulse`.

```bash
opsctl ec2 status                      # id, name, state, type, public IP; exit 1 if none found
opsctl ec2 stop --dry-run              # show what would happen, send nothing
opsctl ec2 stop --yes                  # really stop the running tagged instances
opsctl ec2 start --yes --instance-id i-0abc1234def567890
```

- `start` and `stop` refuse (exit 2) without `--yes`, unless `--dry-run` is given.
- `--instance-id` (repeatable) narrows the target. If **any** given ID is not a tagged instance,
  the whole request is refused and nothing is changed.
- Instances in the wrong state are skipped (`start` needs `stopped`, `stop` needs `running`).

### `opsctl inventory sync [--force]`
Reads the public IP of the single running tagged instance and writes `ansible/inventory/hosts.ini`
from `hosts.ini.example`, replacing only the `ansible_host` value. The IP changes after every
stop/start because the project has no Elastic IP.

- Refuses (exit 2) to overwrite an existing `hosts.ini` without `--force`, before contacting AWS.
- Prints the exact `ssh-keygen -R <old-ip>` command when the IP changed.
- Fails (exit 1) if there is no running instance, more than one, or no public IP yet.

## Minimal IAM policy for the human operator

This is for **you** (the person running opsctl from your laptop). It is separate from the EC2
instance role created by Terraform, which only allows `PutObject`, `GetObject` and `ListBucket`
on the backup bucket for the server's own backup script. opsctl is not meant to run on the server.

Replace the account ID and the bucket name. `Describe*` calls cannot be limited by tag in IAM,
so that one statement uses `*`; everything that changes state is limited by the `Project` tag.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListInstances",
      "Effect": "Allow",
      "Action": "ec2:DescribeInstances",
      "Resource": "*"
    },
    {
      "Sid": "StartStopTaggedInstancesOnly",
      "Effect": "Allow",
      "Action": ["ec2:StartInstances", "ec2:StopInstances"],
      "Resource": "arn:aws:ec2:ap-south-1:111122223333:instance/*",
      "Condition": {
        "StringEquals": {"aws:ResourceTag/Project": "infrapulse"}
      }
    },
    {
      "Sid": "ListBackupBucket",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::infrapulse-backups-REPLACE"
    },
    {
      "Sid": "ReadBucketSettingsForAudit",
      "Effect": "Allow",
      "Action": [
        "s3:GetBucketVersioning",
        "s3:GetEncryptionConfiguration",
        "s3:GetBucketPublicAccessBlock",
        "s3:GetLifecycleConfiguration",
        "s3:GetBucketPolicy"
      ],
      "Resource": "arn:aws:s3:::infrapulse-backups-REPLACE"
    },
    {
      "Sid": "DownloadBackups",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::infrapulse-backups-REPLACE/backups/*"
    }
  ]
}
```

Notes:
- `s3:GetBucket*` would not be enough: encryption and lifecycle use `GetEncryptionConfiguration`
  and `GetLifecycleConfiguration`, so the five audit actions are listed explicitly (no wildcards).
- `s3:ListBucket` is also what `HeadBucket` needs, so it is not narrowed to a prefix.
- `s3:GetObject` is not used by opsctl itself; it lets you download a backup for a restore test.
- The tag condition is only as strong as who may change tags: do not grant `ec2:CreateTags`
  to the same user.
- This policy has not been tested against real AWS. Check it with the IAM policy simulator first.

## Safety design

- Tests force fake AWS credentials, use moto, and block every non-local network connection.
- All HTTP calls have timeouts; AWS clients have connect/read timeouts and limited retries.
- EC2 changes have three layers of tag checks (query filter, ID check, last-moment assertion).
- Nothing that changes state runs without `--yes`, and `--dry-run` sends nothing to AWS.
