# CI/CD workflows

| File | Trigger | What it does |
|------|---------|--------------|
| `ci.yml` | push to `main`, `v*` tags, pull requests | Seven independent checks, then (push only) publishes the image |
| `deploy.yml` | manual (`workflow_dispatch`) | Deploys a published image tag to the EC2 server. **UNTESTED, no server exists yet** |
| `../dependabot.yml` | weekly | Opens update PRs for actions, pip (app, opsctl), docker (app) and terraform |

## ci.yml

| Job | Checks | Local equivalent |
|-----|--------|------------------|
| `app` | ruff and pytest, Python 3.12 (same as `app/Dockerfile`) | `make lint test` |
| `opsctl` | ruff and pytest on Python 3.12 and 3.14 (moto, no real AWS) | `make lint-opsctl test-opsctl` |
| `scripts` | shellcheck only (`make test-scripts` needs the local stack) | `make lint-scripts` |
| `terraform` | `fmt -check`, `init -backend=false`, `validate`; no credentials | same commands in `terraform/` |
| `ansible` | `--syntax-check`, ansible-lint (production profile), yamllint | see `ansible/README.md` |
| `monitoring` | `docker compose config`, `promtool check config` and `check rules` | same commands |
| `docker` | build, run, curl `/health` and `/metrics`, Trivy (fails on fixed HIGH/CRITICAL) | `make docker-build` |
| `publish` | pushes `ghcr.io/ayoitshasya/infrapulse-app`; needs all seven jobs | none (CI only) |

**Why `publish` is inside `ci.yml`:** `needs` ties it to the same commit that just passed.
A separate `workflow_run` workflow runs with the default branch's permissions and has to
look up the right commit and tags itself, which is easier to get wrong.

**Image tags:** the short commit SHA always; `latest` on `main`; `1.2.3` and `1.2` for a
`v1.2.3` tag. Pull requests never push anything.

**Trivy and the Dockerfile:** the `python:3.12-slim` base lags Debian security fixes, so
`app/Dockerfile` runs `apt-get upgrade`. Remove that step once the base image passes the scan
without it. Unfixed vulnerabilities are not failures (nothing can be done about them yet).

## Security rules used everywhere

- Top-level `permissions: contents: read`; only `publish` gets `packages: write`.
- Every action is pinned to a full commit SHA with the version in a comment. Dependabot
  updates them and keeps that format.
- No secret values in any file; `deploy.yml` only references secrets by name.
- CI uses `pull_request`, not `pull_request_target`, so fork PRs get no secrets.
- Old runs on a pull request are cancelled when you push again; runs on `main` are not.

## Deploy (UNTESTED)

`deploy.yml` has never run. Expect small fixes the first time.

1. Settings > Environments > New environment: `production`; add **Required reviewers**.
2. Add these as *environment* secrets: `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`.
   Optional: `EC2_KNOWN_HOSTS` (output of `ssh-keyscan <host>`) to pin the host key;
   without it the key is fetched during the run (trust on first use).
3. The first publish creates a **private** package. Make it public (package settings) or
   run `docker login ghcr.io` on the server, otherwise `docker compose pull` fails.
4. Actions > Deploy > Run workflow, enter an image tag (short SHA, `latest`, `1.2.3`).

The server runs the image through `APP_IMAGE` (see `docker-compose.yml`). Re-running the
Ansible playbook rebuilds the app locally and replaces a deployed GHCR image; deploy again after.
