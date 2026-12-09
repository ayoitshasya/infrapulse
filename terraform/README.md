# InfraPulse Terraform

Terraform code for the InfraPulse AWS infrastructure (region `ap-south-1`).
**Status: written and validated only. Nothing has been deployed.**

## Files

| File | Purpose |
|------|---------|
| `versions.tf` | Terraform and provider version constraints (AWS `~> 6.0`, random `~> 3.6`) |
| `providers.tf` | AWS provider, region from a variable, default tags |
| `variables.tf` | All inputs, each with type, description and validation where useful |
| `network.tf` | Dedicated VPC `10.0.0.0/16`, one public subnet, internet gateway, route table |
| `security.tf` | Security group: ports 22, 8000, 3000, 9090 from `allowed_cidr` only; port 9100 stays closed |
| `iam.tf` | EC2 role, least-privilege S3 policy, instance profile |
| `s3.tf` | Backup bucket: random name suffix, versioning, encryption, public access block, lifecycle, HTTPS-only bucket policy |
| `ec2.tf` | Key pair, Ubuntu 24.04 AMI lookup, t3.micro instance (IMDSv2, encrypted 20 GB gp3) |
| `outputs.tf` | Public IP, SSH command, bucket name, app/Prometheus/Grafana URLs |
| `terraform.tfvars.example` | Template for your own `terraform.tfvars` (git-ignored) |
| `.terraform.lock.hcl` | Pins exact provider versions; committed on purpose |

## Variables

| Variable | Default | Notes |
|----------|---------|-------|
| `region` | `ap-south-1` | |
| `project_name` | `infrapulse` | Prefix for names; lowercase/digits/hyphens |
| `instance_type` | `t3.micro` | |
| `allowed_cidr` | none, required | Your IP, e.g. `203.0.113.7/32`. `0.0.0.0/0` and any prefix shorter than `/16` are rejected |
| `public_key` | none, required | SSH **public** key text |
| `backup_retention_days` | `30` | Expiry for backup objects and old versions |

## Checks that work without AWS credentials

```bash
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```

`terraform plan` needs AWS credentials, so it is not part of this stage.

## Cost note

- One t3.micro instance and a small (20 GB) gp3 volume.
- S3 backups: pennies at this size, and the lifecycle rule stops growth.
- A public IPv4 address is charged hourly by AWS; it is expected to be covered by free plan credits.
- No NAT Gateway, load balancer, RDS or Elastic IP is used.
- Check the AWS billing page yourself before applying.

## Known limitations

- State is local (no remote backend yet).
- Encryption uses AWS-managed keys, not customer-managed KMS keys (the bucket does deny non-HTTPS requests).
- Access control relies on a single IP allow-list; ports are plain HTTP.
