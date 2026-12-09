# InfraPulse Ansible

Configures the EC2 server built by Terraform: Docker, swap, the app and the monitoring stack.
**Status: written and statically checked only. No playbook has been run against any machine.**

## Layout

| Path | Purpose |
|------|---------|
| `ansible.cfg` | Inventory path, roles/collections paths, pipelining, host key checking ON |
| `requirements.yml` | Collection `ansible.posix` (pinned range), needed for `mount` and `sysctl` |
| `inventory/hosts.ini.example` | Template for the real, git-ignored `inventory/hosts.ini` |
| `group_vars/all.yml` | Non-secret settings (repo URL, install dir, swap size, Docker settings) |
| `group_vars/vault.yml.example` | Template for the real, git-ignored `group_vars/vault.yml` (Grafana password) |
| `site.yml` | One play: roles `docker`, `app`, `monitoring` in order, `become: true` |
| `.ansible-lint`, `.yamllint` | Lint settings (production profile; vendored collections excluded) |

## Roles

- **docker** (tag `docker`): installs Docker CE and the compose plugin from Docker's official apt repo
  (key in `/etc/apt/keyrings`, correct CPU architecture and Ubuntu codename), writes
  `/etc/docker/daemon.json` (log rotation), enables the service, adds `ubuntu` to the `docker` group.
  Also creates a swap file (tag `swap`, default 1024 MB, only if the machine has no swap), adds it to
  `/etc/fstab`, and sets `vm.swappiness=10`.
- **app** (tag `app`): checks the password, installs git, clones the public repo to `/opt/infrapulse`
  (branch `main`), renders `.env` (mode 0600, `no_log`), runs `docker compose up -d --build --wait app`.
- **monitoring** (tag `monitoring`): starts Prometheus, node-exporter and Grafana, then checks that
  Prometheus reports all targets up and Grafana's `/api/health` reports `database: ok` (with retries).
- **ops** (tag `ops`): installs the AWS CLI v2 from AWS's installer (skipped if already installed), writes
  `/etc/infrapulse/ops.env` (bucket name, install dir; no secrets), creates `/var/log/infrapulse` with a
  logrotate config, and installs cron jobs for `ubuntu` with an explicit `PATH`: `healthcheck.sh --heal` every
  5 minutes, `backup.sh` daily at 02:00 UTC, `cleanup.sh --yes` Sundays at 03:30 UTC. Output goes to
  `/var/log/infrapulse/*.log`. Refuses to run unless the server time zone is UTC and `backup_bucket` is set.

## Prepare (when the server exists)

All commands run from the `ansible/` folder, using the tools in the repo's virtual environment.

```bash
cd ~/infrapulse/ansible
python3 -m venv ../.venv-ansible                     # skip if it already exists
../.venv-ansible/bin/pip install "ansible-core>=2.22,<2.23" "ansible-lint>=26.11,<26.12" yamllint
../.venv-ansible/bin/ansible-galaxy collection install -r requirements.yml -p ./collections

cp inventory/hosts.ini.example inventory/hosts.ini   # then put the server's IP in ansible_host
cp group_vars/vault.yml.example group_vars/vault.yml # then set a real grafana_admin_password
# also edit group_vars/all.yml: set backup_bucket from `terraform output backup_bucket_name`
```

The public IP changes after every stop/start (no Elastic IP). Update `ansible_host` each time
(`terraform output instance_public_ip`) and run `ssh-keygen -R <old-ip>`.

**Host key checking is on.** Connect once by hand first and compare the fingerprint with the one
shown in the EC2 console output, before trusting it:

```bash
ssh -i ~/.ssh/infrapulse ubuntu@<server-ip>          # answer yes only after checking the fingerprint
```

Optional: encrypt the secrets file with `ansible-vault encrypt group_vars/vault.yml`, then add
`--ask-vault-pass` to every command below.

## Checks that touch no machine

```bash
../.venv-ansible/bin/ansible-playbook -i inventory/hosts.ini.example site.yml --syntax-check
../.venv-ansible/bin/ansible-playbook -i inventory/hosts.ini.example site.yml --list-tasks
../.venv-ansible/bin/ansible-playbook -i inventory/hosts.ini.example site.yml --list-tags
../.venv-ansible/bin/ansible-lint
../.venv-ansible/bin/yamllint .
```

## Run (later, against the real server)

```bash
../.venv-ansible/bin/ansible all -i inventory/hosts.ini -m ansible.builtin.ping    # connectivity test
../.venv-ansible/bin/ansible-playbook site.yml --check --diff                      # dry run (partial, see below)
../.venv-ansible/bin/ansible-playbook site.yml                                     # real run
../.venv-ansible/bin/ansible-playbook site.yml --tags swap                         # only one part
../.venv-ansible/bin/ansible-playbook site.yml --tags app,monitoring               # redeploy only
../.venv-ansible/bin/ansible-playbook site.yml --tags ops                          # AWS CLI, cron, logrotate only
```

Tags: `docker`, `swap`, `app`, `monitoring`, `ops` (and `always` for the OS check). A second run should
report `changed=0` apart from the few tasks noted below. This has not been confirmed yet.

## Notes

- `.env` is owned by the `ubuntu` user (mode 0600) so the cron jobs can run `docker compose`; it is not readable by other users.
- `BIND_ADDRESS=0.0.0.0` is set on the server so the ports can be reached. The AWS security group
  (`allowed_cidr`) is the only access control, and everything is plain HTTP.
- On the first run the repo clone queues a restart of Prometheus and Grafana, so that run shows an extra change.
- Grafana only applies `grafana_admin_password` on the first start of an empty data volume.
- `--check` is only a rough preview: `command` tasks (docker compose, swap) are skipped in check mode,
  so on a brand-new server later tasks cannot be fully simulated.
- The cron jobs have not been installed anywhere. A failing job only writes to its log file: there is no alerting
  yet, so check `/var/log/infrapulse/` (for example `tail /var/log/infrapulse/backup.log`).
