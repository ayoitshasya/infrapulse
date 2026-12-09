# InfraPulse developer shortcuts. Run `make help` to list targets.
# Assumes Linux/WSL (venv binaries live in .venv/bin).

VENV    := .venv
PY      := $(VENV)/bin/python
APP_DIR := app
IMAGE   := infrapulse-app
TAG     := local
PORT    := 8000

.PHONY: help install test lint run docker-build docker-run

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
