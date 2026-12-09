# Deployment runbook (for the owner)

This is a step by step guide for deploying InfraPulse to a real AWS account for the first time.
**It has not been followed yet.** Nothing in this repository has been applied to AWS, so expect to hit
small problems; the troubleshooting table at the end lists the likely ones. Update the status in
`README.md` yourself after a successful run.

Conventions:

- Commands marked **[COSTS MONEY]** create or start billed resources. Commands marked **[DELETES DATA]**
  cannot be undone. Everything else is free or read only.
- Run commands from the repository root unless the step says otherwise.
- Never paste access keys, the vault file or private keys into chat, issues, commits or screenshots.

## 0. Before you start

You need: a Linux shell (WSL2 Ubuntu is fine), `git`, `make`, `terraform` 1.5 or newer (CI uses 1.17.3),
Docker, `ssh`, and the AWS CLI v2. Install the AWS CLI with AWS's official installer:

```bash
curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
unzip -q /tmp/awscliv2.zip -d /tmp && sudo /tmp/aws/install      # you type the sudo password
aws --version
```

Set up the Python tools used below (once):

```bash
make opsctl-install
python3 -m venv .venv-ansible
.venv-ansible/bin/pip install -r ansible/requirements.txt
(cd ansible && ../.venv-ansible/bin/ansible-galaxy collection install -r requirements.yml -p ./collections)
```

## 1. AWS account and a budget alert

1. Create an AWS account (or use a separate throwaway one). Turn on MFA for the root user and then stop using root.
2. In the console go to Billing and Cost Management, then Budgets, and create a budget with an email alert at a
   very low amount (for example 1 USD per month). Do this **before** creating anything.
3. Read the Free Tier page in the Billing console for your account and check which limits apply to you.
   I have not verified current free plan terms, so treat the cost note at the end as a rough guide.

## 2. IAM user for Terraform

Create a dedicated IAM user (not root) for the command line, with MFA on its console login.
This project does not ship a minimal policy for Terraform. It needs to create a VPC and its parts, a key pair,
an EC2 instance, an IAM role, policy and instance profile, and an S3 bucket with its settings.
For a throwaway learning account the simplest option is the `AdministratorAccess` managed policy, which is broad.
If you do that, only use this account for this project, keep the budget alert on, and delete the access key
in step 14. Writing a tighter policy is on the "next steps" list.

Create an access key for the user (CLI use). Keep the secret key out of the repository and out of this chat.

## 3. Configure the AWS CLI

```bash
aws configure --profile infrapulse        # you type the key, secret, region ap-south-1, output json
export AWS_PROFILE=infrapulse
aws sts get-caller-identity               # should show your IAM user, not root
```

`aws configure` stores the keys in `~/.aws/credentials` on your machine, outside the repository.

## 4. SSH key

```bash
ssh-keygen -t ed25519 -f ~/.ssh/infrapulse -C infrapulse     # choose a passphrase
chmod 600 ~/.ssh/infrapulse
```

The Terraform code takes only the public key. The inventory example already points at `~/.ssh/infrapulse`.

## 5. terraform.tfvars

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars        # git ignored
echo "allowed_cidr = \"$(curl -4 -s ifconfig.me)/32\""    # copy this line into terraform.tfvars
cat ~/.ssh/infrapulse.pub                                  # copy into public_key in terraform.tfvars
```

`allowed_cidr` is the only network that can reach SSH, the app, Grafana and Prometheus. Terraform rejects
`0.0.0.0/0`. If your home IP changes later you lose access until you update this value and apply again.

## 6. Plan (free, read only)

```bash
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=tfplan
```

Read the plan. You should see a VPC, one subnet, an internet gateway, a route table and its association, a security group
with four inbound rules and one outbound rule, a key pair, an IAM role, role policy and instance profile, one EC2 instance, and
an S3 bucket with versioning, encryption, public access block, lifecycle rules and a TLS only policy. If you see
a NAT gateway, a load balancer, a database or an Elastic IP, stop: that is not this project.

## 7. Apply **[COSTS MONEY]**

```bash
terraform apply tfplan          # [COSTS MONEY] creates the EC2 instance, its disk and its public IPv4 address
terraform output
cd ..
```

Note `backup_bucket_name` and `instance_public_ip`. The instance needs a minute or two before SSH answers.

## 8. Inventory

The public IP changes after every stop and start. Generate the inventory from the live instance:

```bash
export OPSCTL_REGION=ap-south-1
.venv-opsctl/bin/opsctl ec2 status
.venv-opsctl/bin/opsctl inventory sync
```

This writes `ansible/inventory/hosts.ini` (git ignored) from the example. Or copy the example by hand and set
`ansible_host` to the `instance_public_ip` output. If it prints an `ssh-keygen -R` line, run it.

## 9. Secrets file

```bash
cp ansible/group_vars/vault.yml.example ansible/group_vars/vault.yml     # git ignored
openssl rand -base64 24 | tr -d '/+='                                     # use this as the password
```

Put that value in `grafana_admin_password`. Optional: `ansible-vault encrypt ansible/group_vars/vault.yml`
and then add `--ask-vault-pass` to every playbook command below.

## 10. Check the host key, then run Ansible

Connect once by hand and compare the fingerprint with the one in the EC2 console (instance, Actions, Monitor and
troubleshoot, Get system log), before answering yes:

```bash
ssh -i ~/.ssh/infrapulse ubuntu@<instance_public_ip>
exit
```

Then, from the `ansible` folder:

```bash
cd ansible
BUCKET=$(terraform -chdir=../terraform output -raw backup_bucket_name)
../.venv-ansible/bin/ansible all -i inventory/hosts.ini -m ansible.builtin.ping
../.venv-ansible/bin/ansible-playbook site.yml --syntax-check
../.venv-ansible/bin/ansible-playbook site.yml -e "backup_bucket=$BUCKET" --check --diff   # rough preview only
../.venv-ansible/bin/ansible-playbook site.yml -e "backup_bucket=$BUCKET"                 # real run
cd ..
```

The real run installs Docker, creates a swap file, clones this repository, builds the app image on the server
(slow on a t3.micro, expect several minutes), starts the monitoring stack, installs the AWS CLI, and installs the cron jobs.
It uses the running server and a little network traffic. A second run should report almost no changes; this has
not been confirmed yet.

## 11. Verify

From your laptop (replace `IP`). `opsctl status` also lists Docker containers on the machine where you run it,
so on your laptop it will report the local containers as missing. That is a known limitation. Use the checks below:

```bash
curl -fsS http://IP:8000/health
export OPSCTL_PROMETHEUS_URL=http://IP:9090
.venv-opsctl/bin/opsctl alerts
scripts/traffic.sh http://IP:8000                   # about two minutes of demo traffic
.venv-opsctl/bin/opsctl metrics
```

Open `http://IP:3000` (user `admin`, the vault password) for the Grafana dashboard and `http://IP:9090/alerts` for the alert
rules. These are plain HTTP, so only do this from the allowed network.

## 12. First backup and a restore rehearsal

On the server:

```bash
ssh -i ~/.ssh/infrapulse ubuntu@IP
/opt/infrapulse/scripts/backup.sh                               # uploads to S3 with the instance role
/opt/infrapulse/scripts/restore.sh --list
/opt/infrapulse/scripts/restore.sh --backup latest --dry-run    # downloads and verifies, changes nothing
/opt/infrapulse/scripts/restore.sh --backup latest --yes --stop-grafana   # [DELETES DATA] replaces the Grafana volume
exit
```

A real restore first saves the current volume to `pre-restore-<time>.tar.gz`. On your laptop, with `AWS_PROFILE` set:

```bash
export OPSCTL_BUCKET=<backup_bucket_name>
.venv-opsctl/bin/opsctl backups list
.venv-opsctl/bin/opsctl backups check
.venv-opsctl/bin/opsctl s3 audit
```

The `s3 audit` and `backups` commands have only ever been tested against moto. If the operator IAM policy in
`opsctl/README.md` is used, check it in the IAM policy simulator first.

## 13. Stop or tear down

To pause spending without deleting anything, stop the instance **[COSTS MONEY when started again]**:

```bash
.venv-opsctl/bin/opsctl ec2 stop --dry-run
.venv-opsctl/bin/opsctl ec2 stop --yes
```

A stopped instance still bills for its disk and the bucket. To remove everything, empty the bucket first, because
the bucket is versioned and Terraform will not delete a bucket that still holds objects:

```bash
# [DELETES DATA] removes every backup version in the bucket
.venv-opsctl/bin/python - <<'PY'
import boto3
boto3.resource("s3", region_name="ap-south-1").Bucket("<backup_bucket_name>").object_versions.delete()
PY
cd terraform
terraform plan -destroy
terraform destroy               # [DELETES DATA] removes the server, network, IAM role and bucket
cd ..
```

## 14. Confirm nothing is left running

Run each command and check it returns nothing (a terminated instance can stay visible for about an hour):

```bash
aws ec2 describe-instances --region ap-south-1 --filters "Name=tag:Project,Values=infrapulse" \
  --query "Reservations[].Instances[].[InstanceId,State.Name]" --output text
aws ec2 describe-addresses --region ap-south-1 --query "Addresses[].PublicIp" --output text
aws ec2 describe-volumes --region ap-south-1 --filters "Name=tag:Project,Values=infrapulse" --query "Volumes[].VolumeId" --output text
aws ec2 describe-vpcs --region ap-south-1 --filters "Name=tag:Project,Values=infrapulse" --query "Vpcs[].VpcId" --output text
aws s3 ls | grep infrapulse
aws iam list-roles --query "Roles[?starts_with(RoleName, 'infrapulse')].RoleName" --output text
```

Then in the console: deactivate and delete the IAM access key, check Billing the next day, and keep the budget alert.

## Cost note

Nothing here has been run, so these are expectations, not measurements. The design avoids the usual surprises: no NAT gateway,
no load balancer, no database, no Elastic IP, one t3.micro. Things that can still cost money: the instance hours, the 20 GB
encrypted gp3 disk, S3 storage for backups (small, with a 30 day expiry), and the public IPv4 address that AWS auto assigns to the
instance, because AWS charges for public IPv4 addresses. Whether your account's free plan covers these depends on its terms, so check
the Free Tier page and watch the budget alert. A stopped instance still costs for its disk.

## Troubleshooting first run problems

| Symptom | Likely cause | What to do |
|---------|--------------|------------|
| `No valid credential sources found` | `AWS_PROFILE` not set in this shell | `export AWS_PROFILE=infrapulse`, then `aws sts get-caller-identity` |
| `InvalidClientTokenId` or `SignatureDoesNotMatch` | Wrong or deactivated access key | Run `aws configure --profile infrapulse` again |
| `UnauthorizedOperation` or `AccessDenied` in plan or apply | IAM user lacks permissions | Check the user's policies; see step 2 |
| `allowed_cidr` validation error | `0.0.0.0/0` or a range wider than /16 | Use your own IP with `/32` |
| `public_key` validation error | Pasted the private key or an empty value | Paste the contents of `~/.ssh/infrapulse.pub` |
| SSH or Ansible times out | `allowed_cidr` no longer matches your IP, or the instance is not ready | Compare `curl -4 ifconfig.me` with `terraform.tfvars`, re-apply, wait two minutes |
| `Permission denied (publickey)` | Wrong key or user | Use `-i ~/.ssh/infrapulse` and user `ubuntu` |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The IP was reused or changed | Verify it is your server, then `ssh-keygen -R <ip>` |
| `couldn't resolve module/action 'ansible.posix...'` | Collection not installed | Run the `ansible-galaxy collection install` command in step 0 |
| Ansible stops on a missing `vault.yml` | File not created | Step 9 |
| Ansible rejects the Grafana password | Disallowed characters or under 12 characters | Use the `openssl rand` command in step 9 |
| App build is very slow or killed on the server | Only 1 GB of memory | Confirm the swap file exists with `free -h`; wait; re-run with `--tags app` |
| `permission denied` on the Docker socket right after Ansible | Group change not active in the old SSH session | Log out and in again |
| Grafana password change has no effect | Grafana only reads it on first start of an empty volume | Change it in the Grafana UI, or remove the volume (data loss) |
| `backup.sh` fails with `AccessDenied` | Wrong bucket name in `/etc/infrapulse/ops.env` or instance profile missing | Compare with `terraform output backup_bucket_name`; check the instance profile in the console |
| `opsctl inventory sync` says no running instance | Instance stopped or the Project tag differs | `opsctl ec2 status`; start it with `opsctl ec2 start --yes` |
| `terraform destroy` fails with `BucketNotEmpty` | Backups, including old versions, are in the bucket | Empty it as in step 13, then destroy again |
