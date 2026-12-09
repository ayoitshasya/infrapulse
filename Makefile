# InfraPulse developer shortcuts. Run `make help` to list targets.
# Assumes Linux/WSL (venv binaries live in .venv/bin).

VENV    := .venv
PY      := $(VENV)/bin/python
APP_DIR := app
IMAGE   := infrapulse-app
TAG     := local
PORT    := 8000

.PHONY: help install test lint run docker-build docker-run up down logs traffic lint-scripts test-scripts opsctl-install lint-opsctl test-opsctl

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

$(PY):
	python3 -m venv $(VENV)

install: $(PY) ## Create venv and install app + dev dependencies
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -r $(APP_DIR)/requirements-dev.txt

test: ## Run the pytest suite
	cd $(APP_DIR) && ../$(PY) -m pytest -v

lint: ## Lint and check formatting with ruff
	$(PY) -m ruff check $(APP_DIR)
	$(PY) -m ruff format --check $(APP_DIR)

run: ## Run the API locally with auto-reload
	cd $(APP_DIR) && ../$(PY) -m uvicorn main:app --reload --no-access-log --port $(PORT)

docker-build: ## Build the Docker image
	docker build -t $(IMAGE):$(TAG) $(APP_DIR)

docker-run: ## Run the container in the foreground (Ctrl+C to stop)
	docker run --rm --name $(IMAGE) -p $(PORT):8000 $(IMAGE):$(TAG)

# --- Full local stack (app + Prometheus + node-exporter + Grafana) ---

up: ## Build and start the full stack, wait until healthy
	@test -f .env || { echo "Missing .env: run 'cp .env.example .env' and set a password"; exit 1; }
	docker compose up -d --build --wait

down: ## Stop the stack (keeps data volumes)
	docker compose down

logs: ## Follow logs of all services (Ctrl+C to stop)
	docker compose logs -f --tail=100

traffic: ## Send ~2 minutes of demo traffic to the API
	./scripts/traffic.sh http://localhost:$(PORT)

# --- Ops scripts (scripts/*.sh) ---

lint-scripts: ## Run shellcheck on every shell script (settings in .shellcheckrc)
	shellcheck scripts/*.sh scripts/lib/*.sh

test-scripts: lint-scripts ## Test the ops scripts against the running stack (fake aws, no AWS calls)
	./scripts/test_scripts.sh

# --- opsctl CLI (opsctl/), own virtual environment in .venv-opsctl ---
OPSCTL_VENV := .venv-opsctl

opsctl-install: ## Create .venv-opsctl and install opsctl with dev tools (editable)
	python3 -m venv $(OPSCTL_VENV)
	$(OPSCTL_VENV)/bin/pip install --upgrade pip
	$(OPSCTL_VENV)/bin/pip install -e './opsctl[dev]'

lint-opsctl: ## Lint and check formatting of opsctl with ruff
	$(OPSCTL_VENV)/bin/ruff check opsctl
	$(OPSCTL_VENV)/bin/ruff format --check opsctl

test-opsctl: ## Run the opsctl test suite (moto only, no real AWS)
	cd opsctl && ../$(OPSCTL_VENV)/bin/pytest
