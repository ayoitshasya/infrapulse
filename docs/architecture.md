# Architecture and design decisions

This page explains why the project is built the way it is, including the trade-offs I accepted.
Status: the AWS side (Terraform and Ansible) is written, validated and linted, but it has **not been applied**
to any AWS account. Everything in the "target" sections describes what the code would create, not something
that exists today. The local Docker Compose stack is the only part that has actually run.

## 1. Target infrastructure (code written, not applied)

```mermaid
flowchart TB
    you["Operator laptop<br/>(allowed_cidr, one IP)"]
    subgraph aws["AWS account, region ap-south-1 (target, code written, not applied)"]
        subgraph vpc["VPC 10.0.0.0/16"]
            igw["Internet gateway"]
            subgraph subnet["Public subnet 10.0.1.0/24"]
                sg["Security group<br/>inbound 22, 8000, 3000, 9090<br/>from allowed_cidr only"]
                ec2["EC2 t3.micro, Ubuntu 24.04<br/>20 GB encrypted gp3, IMDSv2 only"]
            end
        end
        profile["IAM role and instance profile<br/>ListBucket, PutObject, GetObject<br/>on the backup bucket only"]
        s3[("S3 backup bucket<br/>versioned, encrypted,<br/>public access blocked,<br/>30 day expiry")]
    end
    you -->|SSH and HTTP| igw --> sg --> ec2
    ec2 -.->|assumes| profile
    profile -->|backups over HTTPS| s3
```

What each piece is for:

| Piece | Purpose |
|-------|---------|
| VPC and public subnet | A private network of my own, with one subnet that has a route to the internet gateway |
| Security group | Firewall on the instance. Only ports 22, 8000, 3000 and 9090, only from `allowed_cidr`. Port 9100 (node exporter) is not opened at all |
| EC2 instance | One t3.micro running Docker. Configured afterwards by Ansible |
| Instance profile | Gives the server temporary credentials, so no access keys are stored on it |
| S3 bucket | Holds the daily backups |

## 2. Runtime layout (what runs today, locally)

```mermaid
flowchart LR
    user["Browser or curl"] --> app["app<br/>FastAPI :8000"]
    app -->|/metrics| prom["Prometheus :9090<br/>alert rules: AppDown, HighErrorRate"]
    node["node exporter<br/>(compose network only)"] --> prom
    prom --> graf["Grafana :3000<br/>dashboard"]
    cron["cron on the server (target):<br/>healthcheck.sh, backup.sh, cleanup.sh"] -.->|restart app, archive Grafana volume| app
    cron -.->|upload| s3[("S3")]
```

Solid lines run locally today with `make up`. The cron jobs exist only as Ansible code and as scripts
that were tested locally against a fake `aws` command.

## 3. CI/CD flow

```mermaid
flowchart LR
    push["Push or pull request"] --> ci
    subgraph ci["ci.yml: independent jobs"]
        a["app"]
        b["opsctl 3.12, 3.14"]
        c["scripts"]
        d["terraform"]
        e["ansible"]
        f["monitoring"]
        g["docker + Trivy"]
    end
    ci -->|all pass, push to main or v tag| pub["publish job<br/>ghcr.io/ayoitshasya/infrapulse-app"]
    pub -.->|manual, reviewer approves| dep["deploy.yml<br/>SSH, compose pull, health check<br/>UNTESTED"]
    dep -.-> ec2["EC2 server (does not exist yet)"]
```

Pull requests run the checks but never publish. The deploy workflow has never run, because there is no server.

## 4. Decisions and trade-offs

### Why a dedicated VPC and not the default one
The default VPC exists in every region with permissive defaults and is not described in code. A dedicated VPC
is reproducible, reviewable and isolated from anything else in the account. The cost is a few more Terraform
resources. There is one public subnet and nothing private, which means **no NAT gateway**: a NAT gateway is billed
by the hour and this project is meant to stay inside the AWS free plan.

### Why no Elastic IP
An Elastic IP that is not attached to a running instance costs money, and I wanted nothing that could bill
silently. The trade-off is that the public IP changes every time the instance is stopped and started. That has
three consequences, all handled in tooling: the security group is tied to my IP, not the server's, so it is
unaffected; `opsctl inventory sync` rewrites the Ansible inventory from the live IP; and the old SSH host key
has to be removed with `ssh-keygen -R <old-ip>`. A real service would use a DNS name and a stable address.

### Why IMDSv2 only
The instance metadata service hands out the role's temporary credentials. Version 1 answers a plain HTTP GET,
which is what a server side request forgery bug can exploit. Version 2 needs a session token obtained with a PUT
request, which that class of bug usually cannot do. Terraform sets `http_tokens = "required"`. The cost is that
old tools that only speak v1 will fail, which is not a concern for this setup.

### Why the IAM role cannot delete
The server role allows `s3:ListBucket`, `s3:PutObject` and `s3:GetObject` on the one backup bucket, and nothing
else. There is no `s3:DeleteObject`, so a compromised server cannot erase its own backups. Old backups are removed
by an S3 lifecycle rule (30 days by default), which runs inside S3 and needs no permission from the server.
Versioning is on as well. The trade-off is that I cannot prune backups from the server by hand. I have to
do that from my own account. Another consequence: `terraform destroy` will fail on a bucket that still holds
objects, because the bucket does not set `force_destroy`. The runbook covers emptying it first.

### Why plain HTTP behind an IP allow list, and the risk
The app, Prometheus and Grafana are served over plain HTTP, reachable only from `allowed_cidr`, which the
variable validation forces to be `/16` or narrower and never `0.0.0.0/0`. I did this to avoid buying a domain
and managing certificates in a learning project. **The risk is real:** anything between my machine and the server,
including the Grafana login and session cookie, is readable by someone on the network path. The allow list limits
who can connect, but it does not protect the traffic, and anyone who shares my public IP (for example behind the same
home router or a carrier NAT) is also allowed in. Mitigations in place: a long random Grafana password, ports bound
by `BIND_ADDRESS`, node exporter never exposed. Not done: TLS. The next step would be a reverse proxy with a
certificate, or reaching the dashboards through an SSH tunnel and closing the ports.

### Why cron scripts and self healing
`healthcheck.sh --heal` runs every 5 minutes from cron and restarts the app container if its health check fails,
at most once per 5 minutes. `backup.sh` runs daily and `cleanup.sh` weekly. Cron is already on the server, has no
moving parts of its own, and the scripts are plain Bash that can be read in one sitting and checked with shellcheck.
The limits: it only restarts the app, not the host; a failing job only writes to a log file in
`/var/log/infrapulse/` and nobody is paged; and the 5 minute cooldown means a crash loop is slow to react. Alertmanager
and a real alert route are the obvious next step, and are listed in the README.

### Why Ansible builds on the server
The Ansible app role clones this repository onto the server and runs `docker compose up --build`. That keeps the
first deployment simple, with no registry, no credentials and no extra moving parts. The costs are real: building
on a 1 GB t3.micro is slow and needs a swap file (the Docker role creates one), build tooling ends up on the
production host, and the server runs whatever is on the `main` branch at that moment. Later work added a published
image on GHCR and an `APP_IMAGE` variable in `docker-compose.yml`, so the deploy workflow can run a prebuilt image
instead. That path is untested. Re-running the Ansible app role rebuilds locally and replaces a deployed GHCR image.

## 5. Other choices worth knowing

- **Image and scanning:** the app image runs as a non root user. CI scans it with Trivy and fails on fixed
  HIGH or CRITICAL findings. Because the base image lags Debian fixes, the Dockerfile runs `apt-get upgrade`. That
  step is temporary and has a comment saying when to remove it.
- **Dependabot pull request for Python 3.13:** the `python:3.13-slim` base ships a pip that vendors vulnerable
  libraries (msgpack, setuptools, urllib3), so the Trivy gate fails it. That pull request is intentionally left open and red.
- **Secrets:** nothing secret is committed. The Grafana password lives in a git ignored `vault.yml` and a
  `.env` file with mode 0600 on the server. The deploy workflow only references secret names.
- **Tests without AWS:** the AWS code in `opsctl` is tested with moto, with fake credentials forced in and
  non local network access blocked. It has never talked to real AWS.
